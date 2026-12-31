"""Configuration loading and strict validation for Virgin BTC Miner."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .address import AddressError, validate_address, validate_worker_name

HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
MINER_KINDS = frozenset({"cgminer", "bfminer", "cpuminer", "cpu-python", "custom"})
STRATUM_PROTOCOLS = frozenset({"v1", "v2"})
PAYOUT_APIS = frozenset({"mempool.space", "none"})

DEFAULTS: dict[str, Any] = {
    "schema_version": 1,
    "address": None,
    "worker_name": None,
    "network": "mainnet",
    "pool": {
        "name": "public-pool.io",
        "stratum_host": "public-pool.io",
        "stratum_port": 3333,
        "stratum_tls_port": 4333,
        "v2_port": 23330,
        "v2_authority_pubkey": "9c4zpyJ2ndm4e8sP2uNc1VNCGxYjqaxWS6wUCjk8zFj6njFquH6",
        "api_base_url": "https://public-pool.io",
        "password": "x",
        "tls": False,
        "stratum_protocol": "v1",
    },
    "miner": {
        "kind": "cgminer",
        "binary": "/opt/virgin-btc-miner/bin/cgminer",
        "api_bind": "127.0.0.1:4028",
        "extra_args": [],
        "expected_hashrate_gh_s": None,
    },
    "monitor": {
        "interval_seconds": 900,
        "min_expected_hashrate_gh_s": 0.000001,
        "max_rejected_ratio": 0.05,
        "max_stale_seconds": 3600,
        "min_accepted_shares": 1,
        "payout_api": "mempool.space",
        "mempool_api_base": "https://mempool.space",
    },
    "systemd": {
        "service_name": "virgin-btc-miner",
        "user": "vbtc",
    },
}


class ConfigError(ValueError):
    """Raised when configuration cannot be loaded or validated."""


def _merge(defaults: dict[str, Any], overrides: dict[str, Any], path: str = "") -> dict[str, Any]:
    result = copy.deepcopy(defaults)
    for key, value in overrides.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge(result[key], value, f"{path}.{key}" if path else key)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if not target.is_file():
        raise ConfigError(f"config file not found: {target}")
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid JSON in {target}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a JSON object")
    return _merge(DEFAULTS, raw)


def _is_https_url(value: Any, *, allow_local_http: bool = False) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    if parsed.scheme == "https" and parsed.hostname and not parsed.query and not parsed.fragment:
        return True
    if allow_local_http and parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"):
        return True
    return False


def _is_port(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _is_number(value: Any, minimum: float = 0.0) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value >= minimum
        and value == value  # reject NaN
        and value != float("inf")
    )


def validate_config(config: dict[str, Any]) -> list[str]:
    """Return a list of human-readable validation errors (empty means valid)."""
    errors: list[str] = []

    if config.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if config.get("network") != "mainnet":
        errors.append("network must be 'mainnet' (public-pool.io is a mainnet-only pool)")

    try:
        validate_address(config.get("address"), "mainnet")
    except AddressError as exc:
        errors.append(f"address: {exc}")
    try:
        validate_worker_name(config.get("worker_name"))
    except AddressError as exc:
        errors.append(f"worker_name: {exc}")

    pool = config.get("pool", {})
    if not isinstance(pool, dict):
        errors.append("pool must be an object")
        pool = {}
    if not isinstance(pool.get("stratum_host"), str) or not HOSTNAME_RE.fullmatch(pool["stratum_host"]):
        errors.append("pool.stratum_host must be a bare hostname (no scheme, port, or path)")
    for port_key in ("stratum_port", "stratum_tls_port", "v2_port"):
        if not _is_port(pool.get(port_key)):
            errors.append(f"pool.{port_key} must be an integer in 1..65535")
    if not _is_https_url(pool.get("api_base_url"), allow_local_http=True):
        errors.append("pool.api_base_url must be an https:// URL")
    if not isinstance(pool.get("password"), str) or not 1 <= len(pool["password"]) <= 128:
        errors.append("pool.password must be a string of 1..128 characters")
    elif any(ord(c) < 32 or ord(c) == 127 for c in pool["password"]):
        errors.append("pool.password must not contain control characters")
    if not isinstance(pool.get("tls"), bool):
        errors.append("pool.tls must be a boolean")
    if pool.get("stratum_protocol") not in STRATUM_PROTOCOLS:
        errors.append("pool.stratum_protocol must be 'v1' or 'v2'")
    pubkey = pool.get("v2_authority_pubkey")
    if not isinstance(pubkey, str) or not TOKEN_RE.fullmatch(pubkey):
        errors.append("pool.v2_authority_pubkey must be a 32..128 char URL-safe token as shown in the pool overview")

    miner = config.get("miner", {})
    if not isinstance(miner, dict):
        errors.append("miner must be an object")
        miner = {}
    if miner.get("kind") not in MINER_KINDS:
        errors.append(f"miner.kind must be one of {sorted(MINER_KINDS)}")
    if pool.get("stratum_protocol") == "v2" and miner.get("kind") != "custom":
        errors.append("Stratum V2 requires miner.kind='custom' with an SV2-compatible miner")
    binary = miner.get("binary")
    if not isinstance(binary, str) or not binary.startswith("/") or "\x00" in binary:
        errors.append("miner.binary must be an absolute path")
    bind = miner.get("api_bind")
    if not isinstance(bind, str) or ":" not in bind:
        errors.append("miner.api_bind must be '<loopback_host>:<port>'")
    else:
        host, _, port_text = bind.rpartition(":")
        if host not in ("127.0.0.1", "::1", "localhost"):
            errors.append("miner.api_bind host must be loopback only (127.0.0.1, ::1, or localhost)")
        if not port_text.isdigit() or not _is_port(int(port_text)):
            errors.append("miner.api_bind port must be an integer in 1..65535")
    extra = miner.get("extra_args")
    if not isinstance(extra, list) or any(not isinstance(arg, str) or "\x00" in arg for arg in extra):
        errors.append("miner.extra_args must be a list of strings without NUL bytes")
    expected = miner.get("expected_hashrate_gh_s")
    if expected is not None and not _is_number(expected):
        errors.append("miner.expected_hashrate_gh_s must be a non-negative number or null")

    monitor = config.get("monitor", {})
    if not isinstance(monitor, dict):
        errors.append("monitor must be an object")
        monitor = {}
    if not isinstance(monitor.get("interval_seconds"), int) or not 60 <= monitor["interval_seconds"] <= 86400:
        errors.append("monitor.interval_seconds must be an integer in 60..86400")
    if not _is_number(monitor.get("min_expected_hashrate_gh_s")):
        errors.append("monitor.min_expected_hashrate_gh_s must be a non-negative number")
    if not _is_number(monitor.get("max_rejected_ratio")) or monitor["max_rejected_ratio"] > 1:
        errors.append("monitor.max_rejected_ratio must be a number in 0..1")
    if not isinstance(monitor.get("max_stale_seconds"), (int, float)) or monitor["max_stale_seconds"] < 60:
        errors.append("monitor.max_stale_seconds must be >= 60")
    if not isinstance(monitor.get("min_accepted_shares"), int) or monitor["min_accepted_shares"] < 0:
        errors.append("monitor.min_accepted_shares must be a non-negative integer")
    if monitor.get("payout_api") not in PAYOUT_APIS:
        errors.append("monitor.payout_api must be 'mempool.space' or 'none'")
    if not _is_https_url(monitor.get("mempool_api_base")):
        errors.append("monitor.mempool_api_base must be an https:// URL")

    systemd = config.get("systemd", {})
    if not isinstance(systemd, dict):
        errors.append("systemd must be an object")
        systemd = {}
    for key in ("service_name", "user"):
        value = systemd.get(key)
        if not isinstance(value, str) or not NAME_RE.fullmatch(value):
            errors.append(f"systemd.{key} must match {NAME_RE.pattern}")

    unknown_top = set(config) - set(DEFAULTS)
    if unknown_top:
        errors.append(f"unknown top-level keys: {', '.join(sorted(unknown_top))}")
    return errors


def assert_valid(config: dict[str, Any]) -> dict[str, Any]:
    errors = validate_config(config)
    if errors:
        raise ConfigError("configuration validation failed:\n  - " + "\n  - ".join(errors))
    return config


def stratum_url(config: dict[str, Any], *, protocol: str | None = None, tls: bool | None = None) -> str:
    pool = config["pool"]
    proto = protocol or pool["stratum_protocol"]
    use_tls = pool["tls"] if tls is None else tls
    host = pool["stratum_host"]
    if proto == "v2":
        return f"stratum2+tcp://{host}:{pool['v2_port']}/{pool['v2_authority_pubkey']}"
    scheme = "stratum+ssl" if use_tls else "stratum+tcp"
    port = pool["stratum_tls_port"] if use_tls else pool["stratum_port"]
    return f"{scheme}://{host}:{port}"


def stratum_username(config: dict[str, Any]) -> str:
    worker = validate_worker_name(config.get("worker_name"))
    address, _ = validate_address(config["address"], config.get("network", "mainnet"))
    return f"{address}.{worker}" if worker else address


def redacted(config: dict[str, Any]) -> dict[str, Any]:
    """Return a copy suitable for logs (password replaced)."""
    safe = copy.deepcopy(config)
    if "password" in safe.get("pool", {}):
        safe["pool"]["password"] = "***"
    return safe
