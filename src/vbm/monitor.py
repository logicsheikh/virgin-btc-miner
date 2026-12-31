"""Health monitoring and alert evaluation for an Ubuntu mining worker."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any
from urllib.parse import urlparse

from . import state
from .miner import MinerApiError, get_miner_status
from .pool import PoolClient, PoolError

EXIT_HEALTHY = 0
EXIT_WARNING = 1
EXIT_CRITICAL = 2


def systemd_is_active(service_name: str) -> bool | None:
    """Return True/False for systemd units, or None if systemd is unavailable."""
    if shutil.which("systemctl") is None:
        return None
    try:
        completed = subprocess.run(
            ["systemctl", "is-active", "--quiet", service_name],
            check=False,
            capture_output=True,
            timeout=5,
        )
        return completed.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return None


def evaluate_health(config: dict[str, Any], pool_info: dict[str, Any] | None, pool_stats: dict[str, Any] | None,
                    local_miner: dict[str, Any], service_active: bool | None,
                    stratum: dict[str, Any] | None = None, *, pool_only: bool = False) -> list[dict[str, str]]:
    """Return alert objects with ``code``, ``severity`` and ``message``."""
    alerts: list[dict[str, str]] = []
    monitor = config["monitor"]

    def add(code: str, severity: str, message: str) -> None:
        alerts.append({"code": code, "severity": severity, "message": message})

    if pool_info is None and pool_stats is None:
        add("POOL_API_UNREACHABLE", "critical", "public-pool.io API is unreachable")
    if stratum is not None and not stratum.get("authorized"):
        if stratum.get("supported", True):
            add("STRATUM_AUTH_FAILED", "critical", stratum.get("error") or "pool rejected Stratum authorization")
        else:
            add("STRATUM_CHECK_UNSUPPORTED", "warning", stratum.get("error") or "configured Stratum protocol was not checked")

    if not pool_only:
        if not local_miner.get("reachable"):
            add("LOCAL_MINER_UNREACHABLE", "critical", local_miner.get("error", "local miner API unreachable"))
        if service_active is False:
            add("MINER_SERVICE_INACTIVE", "critical", f"systemd unit {config['systemd']['service_name']} is not active")

        hashrate = local_miner.get("hashrate_hs")
        min_hs = float(monitor["min_expected_hashrate_gh_s"]) * 1e9
        if hashrate is not None and hashrate < min_hs:
            add("LOW_HASHRATE", "critical", f"local hashrate {hashrate / 1e9:.6g} GH/s is below {min_hs / 1e9:.6g} GH/s")

        accepted = local_miner.get("accepted_shares")
        rejected = local_miner.get("rejected_shares")
        if isinstance(accepted, int) and isinstance(rejected, int) and accepted + rejected > 0:
            ratio = rejected / (accepted + rejected)
            if ratio > float(monitor["max_rejected_ratio"]):
                add("HIGH_REJECT_RATIO", "warning", f"rejected share ratio {ratio:.2%} exceeds {monitor['max_rejected_ratio']:.2%}")

        active_pool = local_miner.get("active_pool")
        if isinstance(active_pool, str) and active_pool:
            host = urlparse(active_pool.replace("stratum+ssl", "https").replace("stratum+tcp", "http").replace("stratum2+tcp", "http")).hostname
            if host and host != config["pool"]["stratum_host"]:
                add("ACTIVE_POOL_MISMATCH", "warning", f"miner is connected to {host}, expected {config['pool']['stratum_host']}")

    pool_accepted = (pool_stats or {}).get("accepted_shares")
    if isinstance(pool_accepted, (int, float)) and pool_accepted < monitor["min_accepted_shares"]:
        add("NO_ACCEPTED_SHARES", "warning", f"pool reports {pool_accepted} accepted shares (minimum {monitor['min_accepted_shares']})")

    return alerts


def collect(config: dict[str, Any], *, timeout: float = 10.0, stratum_check: bool = False,
            pool_only: bool = False) -> dict[str, Any]:
    """Collect a single monitoring snapshot."""
    pool_client = PoolClient(config, timeout=timeout)
    pool_info: dict[str, Any] | None = None
    pool_stats: dict[str, Any] | None = None
    pool_errors: list[str] = []
    try:
        pool_info = pool_client.pool_info()
    except Exception as exc:  # noqa: BLE001 - monitoring must survive any pool client failure
        pool_errors.append(str(exc))
    try:
        pool_stats = pool_client.miner_stats()
    except Exception as exc:  # noqa: BLE001 - monitoring must survive any pool client failure
        pool_errors.append(str(exc))

    if pool_only:
        local_miner = {"api": "pool-only", "reachable": True, "note": "local miner checks skipped (GitHub-hosted runner)"}
        service_active = None
    else:
        try:
            local_miner = get_miner_status(config, timeout=min(timeout, 5.0))
        except MinerApiError as exc:
            local_miner = {"api": config["miner"]["kind"], "reachable": False, "error": str(exc)}
        service_active = systemd_is_active(config["systemd"]["service_name"])

    stratum = pool_client.check_stratum(timeout=timeout) if stratum_check else None
    alerts = evaluate_health(config, pool_info, pool_stats, local_miner, service_active, stratum, pool_only=pool_only)
    severity = "critical" if any(a["severity"] == "critical" for a in alerts) else "warning" if alerts else "healthy"

    return {
        "checked_at": state.utc_now_iso(),
        "address": config["address"],
        "worker_name": config.get("worker_name"),
        "status": severity,
        "alerts": alerts,
        "pool": {
            "info": {k: v for k, v in (pool_info or {}).items() if k != "raw"},
            "miner_stats": {k: v for k, v in (pool_stats or {}).items() if k != "raw"},
            "errors": pool_errors,
        },
        "local_miner": {k: v for k, v in local_miner.items() if not k.startswith("raw_")},
        "systemd_active": service_active,
        "stratum": stratum,
    }


def run_monitor(config: dict[str, Any], state_dir: str = "state", *, timeout: float = 10.0,
                stratum_check: bool = False, pool_only: bool = False) -> tuple[dict[str, Any], int]:
    """Collect, persist and return a monitoring snapshot plus process exit code."""
    report = collect(config, timeout=timeout, stratum_check=stratum_check, pool_only=pool_only)
    directory = state.ensure_dir(state_dir)
    payload = dict(report)
    payload["exit_code"] = EXIT_CRITICAL if report["status"] == "critical" else EXIT_WARNING if report["status"] == "warning" else EXIT_HEALTHY
    state.write_json_atomic(directory / "report.json", payload)
    state.append_jsonl(directory / "monitor.jsonl", payload)
    state.append_session_event(
        directory,
        {
            "event": "snapshot",
            "address": config["address"],
            "worker_name": config.get("worker_name"),
            "miner": config["miner"]["kind"],
            "status": report["status"],
            "local_miner": report["local_miner"],
            "pool": report["pool"],
            "stratum": report.get("stratum"),
            "alerts": report["alerts"],
        },
    )
    return payload, payload["exit_code"]
