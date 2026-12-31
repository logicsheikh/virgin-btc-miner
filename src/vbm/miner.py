"""Local miner status collection (cgminer/bfminer socket API, cpuminer HTTP API)."""

from __future__ import annotations

import json
import os
import re
import socket
import time
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

from .pool import parse_hashrate

API_MULTIPLIERS = {
    "H": 1,
    "KH": 1e3,
    "MH": 1e6,
    "GH": 1e9,
    "TH": 1e12,
    "PH": 1e15,
}
API_SUFFIX_TO_UNIT = {
    "THS": "TH",
    "GHS": "GH",
    "MHS": "MH",
    "KHS": "KH",
    "PHS": "PH",
    "TH/S": "TH",
    "GH/S": "GH",
    "MH/S": "MH",
    "KH/S": "KH",
    "H/S": "H",
}
KV_RE = re.compile(r"([A-Za-z0-9_ ./%-]+?)=([^,]*)")


class MinerApiError(RuntimeError):
    """Raised when the local miner API cannot be queried."""


def _send_command(host: str, port: int, command: str, timeout: float) -> str:
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall((json.dumps({"command": command}) + "\n").encode("utf-8"))
        chunks: list[bytes] = []
        while len(chunks) < 256:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks).decode("utf-8", errors="replace")


def _parse_cgminer_response(text: str) -> dict[str, list[dict[str, Any]]]:
    """Parse either cgminer JSON API or legacy semicolon/comma text API."""
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise MinerApiError(f"invalid JSON from miner API: {exc}") from exc
        result: dict[str, list[dict[str, Any]]] = {}
        for key, value in payload.items():
            if isinstance(value, list) and all(isinstance(item, dict) for item in value):
                result[key.upper()] = value
            elif isinstance(value, dict):
                result[key.upper()] = [value]
        return result

    sections: dict[str, list[dict[str, Any]]] = {}
    current = "STATUS"
    for line in stripped.splitlines():
        line = line.strip()
        if not line:
            continue
        if "=" not in line and "," not in line:
            current = line.upper()
            sections.setdefault(current, [])
            continue
        pairs = {k.strip().upper(): v.strip() for k, v in KV_RE.findall(line)}
        if pairs:
            sections.setdefault(current, []).append(pairs)
    return sections


def _extract_hashrate(data: dict[str, Any]) -> float | None:
    for key, value in data.items():
        upper = str(key).upper().replace("_", " ")
        if not any(token in upper for token in ("GHS", "MHS", "THS", "KHS", "PHS", "HASHRATE", "H/S")):
            continue
        match = re.search(r"(THS|GHS|MHS|KHS|PHS|TH/S|GH/S|MH/S|KH/S|H/S)", upper)
        unit = API_SUFFIX_TO_UNIT.get(match.group(1), "H") if match else "H"
        multiplier = API_MULTIPLIERS[unit]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value) * multiplier
        if isinstance(value, str):
            parsed = parse_hashrate(value)
            if parsed is not None:
                # Numeric string (e.g. "GHS av"="12.5") inherits key's unit;
                # strings with explicit units are already converted.
                return parsed if re.search(r"(H|KH|MH|GH|TH|PH|EH)", value, re.IGNORECASE) else parsed * multiplier
    return None


def _first(data: dict[str, Any], *names: str, default: Any = None) -> Any:
    lookup = {str(k).upper().replace("_", " "): v for k, v in data.items()}
    for name in names:
        value = lookup.get(name.upper().replace("_", " "))
        if value is not None:
            return value
    return default


def cgminer_api(host: str, port: int, timeout: float = 5.0) -> dict[str, Any]:
    """Query cgminer-compatible JSON/text API for summary and pools."""
    try:
        summary = _parse_cgminer_response(_send_command(host, port, "summary", timeout))
        pools = _parse_cgminer_response(_send_command(host, port, "pools", timeout))
    except (OSError, MinerApiError) as exc:
        raise MinerApiError(f"cgminer API at {host}:{port} unreachable: {exc}") from exc

    summary_row = (summary.get("SUMMARY") or [{}])[0]
    pool_rows = pools.get("POOLS") or []
    accepted = _first(summary_row, "Accepted", "accepted_shares", "ACCEPTED", default=0)
    rejected = _first(summary_row, "Rejected", "rejected_shares", "REJECTED", default=0)
    active_pool = next((p.get("URL") or p.get("url") for p in pool_rows if str(p.get("Status", "")).upper() == "ALIVE"), None)
    return {
        "api": "cgminer",
        "reachable": True,
        "hashrate_hs": _extract_hashrate(summary_row),
        "accepted_shares": _to_int(accepted),
        "rejected_shares": _to_int(rejected),
        "best_share": _first(summary_row, "Best Share", "best_share", "BestShare"),
        "active_pool": active_pool,
        "pool_statuses": [
            {"url": p.get("URL") or p.get("url"), "status": p.get("Status") or p.get("status")}
            for p in pool_rows
        ],
        "devices": len(summary.get("DEVS") or []),
        "raw_summary": summary_row,
    }


def cpuminer_api(host: str, port: int, timeout: float = 5.0) -> dict[str, Any]:
    """Query cpuminer-opt HTTP API (--api-bind)."""
    url = f"http://{host}:{port}/"
    try:
        with urlopen(url, timeout=timeout) as response:
            payload = json.loads(response.read(1024 * 1024).decode("utf-8"))
    except (URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise MinerApiError(f"cpuminer HTTP API at {url} unreachable: {exc}") from exc
    if not isinstance(payload, dict):
        raise MinerApiError("cpuminer API did not return a JSON object")
    flat = _flatten_cpuminer(payload)
    return {
        "api": "cpuminer",
        "reachable": True,
        "hashrate_hs": _extract_hashrate(flat),
        "accepted_shares": _to_int(_first(flat, "Accepted", "accepted", "accepted_shares", default=0)),
        "rejected_shares": _to_int(_first(flat, "Rejected", "rejected", "rejected_shares", default=0)),
        "best_share": _first(flat, "Best Share", "best_share", "BestShare"),
        "active_pool": _first(flat, "URL", "url", "Pool", "pool"),
        "pool_statuses": [],
        "devices": _to_int(_first(flat, "CPUs", "cpus", "Threads", "threads", default=0)),
        "raw_summary": flat,
    }


def _flatten_cpuminer(payload: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(payload)
    for key in ("summary", "Summary", "SUMMARY", "stats", "Stats"):
        section = payload.get(key)
        if isinstance(section, dict):
            merged.update(section)
    return merged


def _to_int(value: Any) -> int | None:
    try:
        return int(str(value).split()[0])
    except (TypeError, ValueError, IndexError):
        return None


def cpu_python_status(state_dir: str | Path, max_age_seconds: float = 60.0) -> dict[str, Any]:
    """Read status written by the built-in Python CPU miner."""
    path = Path(state_dir) / "cpu-miner.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"api": "cpu-python", "reachable": False, "error": f"no CPU miner status at {path}"}
    if not isinstance(data, dict):
        return {"api": "cpu-python", "reachable": False, "error": "invalid CPU miner status"}
    try:
        updated = time.strptime(data.get("updated_at", ""), "%Y-%m-%dT%H:%M:%SZ")
        age = time.time() - time.mktime(updated)
    except (TypeError, ValueError):
        age = float("inf")
    reachable = bool(data.get("running")) and age <= max_age_seconds
    return {
        "api": "cpu-python",
        "reachable": reachable,
        "session_id": data.get("session_id"),
        "hashrate_hs": data.get("hashrate_hs"),
        "accepted_shares": data.get("accepted_shares", 0),
        "rejected_shares": data.get("rejected_shares", 0),
        "active_pool": data.get("active_pool"),
        "difficulty": data.get("difficulty"),
        "hashes": data.get("hashes"),
        "error": data.get("error") if not reachable else None,
    }


def get_miner_status(config: dict[str, Any], timeout: float = 5.0,
                     state_dir: str | Path | None = None) -> dict[str, Any]:
    host, _, port_text = config["miner"]["api_bind"].rpartition(":")
    port = int(port_text)
    kind = config["miner"]["kind"]
    if kind == "cpu-python":
        directory = state_dir or os.environ.get("VBM_STATE_DIR") or "/var/lib/virgin-btc-miner"
        return cpu_python_status(directory)
    if kind == "cpuminer":
        return cpuminer_api("127.0.0.1" if host == "localhost" else host, port, timeout)
    try:
        status = cgminer_api("127.0.0.1" if host == "localhost" else host, port, timeout)
    except MinerApiError as exc:
        return {"api": "cgminer", "reachable": False, "error": str(exc), "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    return status
