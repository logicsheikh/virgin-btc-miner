"""Deterministic miner command-line construction (no shell interpolation)."""

from __future__ import annotations

from typing import Any

from .config import stratum_url, stratum_username


def build_miner_argv(config: dict[str, Any]) -> list[str]:
    """Build the exact argv used by the systemd miner service."""
    miner = config["miner"]
    pool = config["pool"]
    binary = miner["binary"]
    url = stratum_url(config)
    username = stratum_username(config)
    password = pool["password"]
    api_bind = miner["api_bind"]
    host, _, port = api_bind.rpartition(":")
    extra = list(miner["extra_args"])
    kind = miner["kind"]

    if kind == "cgminer":
        argv = [
            binary,
            "--url", url,
            "--user", username,
            "--pass", password,
            "--api-listen",
            "--api-allow", f"W:{host}",
            "--api-port", port,
        ]
    elif kind == "bfminer":
        argv = [
            binary,
            "-o", url,
            "-u", username,
            "-p", password,
            "--api-listen",
            "--api-allow", f"W:{host}",
            "--api-port", port,
        ]
    elif kind == "cpuminer":
        argv = [
            binary,
            "-o", url,
            "-u", username,
            "-p", password,
            "--api-bind", api_bind,
        ]
    elif kind == "cpu-python":
        argv = [
            binary,
            "-m", "vbm", "cpu-miner",
            "--config", "/etc/virgin-btc-miner/config.json",
            "--state-dir", "/var/lib/virgin-btc-miner",
        ]
    elif kind == "custom":
        substitutions = {
            "{binary}": binary,
            "{stratum_url}": url,
            "{username}": username,
            "{password}": password,
            "{address}": config["address"],
            "{worker_name}": config.get("worker_name") or "",
            "{api_bind}": api_bind,
            "{api_host}": host,
            "{api_port}": port,
        }
        argv = [binary]
        for template in extra:
            arg = template
            for needle, replacement in substitutions.items():
                arg = arg.replace(needle, replacement)
            argv.append(arg)
        extra = []
    else:
        raise ValueError(f"unknown miner kind: {kind}")

    argv.extend(extra)
    return argv


def render_env_lines(config: dict[str, Any], argv: list[str]) -> dict[str, str]:
    """Produce key/value pairs for /etc/virgin-btc-miner/miner.env."""
    import json

    return {
        "VBM_BTC_ADDRESS": config["address"],
        "VBM_WORKER_NAME": config.get("worker_name") or "",
        "VBM_POOL_HOST": config["pool"]["stratum_host"],
        "VBM_POOL_PORT": str(config["pool"]["stratum_port"]),
        "VBM_POOL_PASSWORD": config["pool"]["password"],
        "VBM_STRATUM_URL": stratum_url(config),
        "VBM_STRATUM_USER": stratum_username(config),
        "VBM_MINER_KIND": config["miner"]["kind"],
        "VBM_MINER_BINARY": config["miner"]["binary"],
        "VBM_MINER_API_BIND": config["miner"]["api_bind"],
        "VBM_MINER_ARGV": json.dumps(argv, separators=(",", ":")),
        "PYTHONPATH": "/opt/virgin-btc-miner/src",
    }
