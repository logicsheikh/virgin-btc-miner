"""public-pool.io HTTP API client and Stratum V1 connectivity self-check."""

from __future__ import annotations

import json
import math
import re
import socket
import ssl
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from .config import stratum_url, stratum_username

USER_AGENT = "virgin-btc-miner/0.1.0"
HASHRATE_RE = re.compile(
    r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(H|KH|MH|GH|TH|PH|EH|ZH)?\s*(?:/\s*s|s)?\s*$",
    re.IGNORECASE,
)
HASHRATE_UNITS = {"": 1, "H": 1, "KH": 1e3, "MH": 1e6, "GH": 1e9, "TH": 1e12, "PH": 1e15, "EH": 1e18, "ZH": 1e21}


class PoolError(RuntimeError):
    """Raised when the pool API or Stratum endpoint cannot be reached or parsed."""


def parse_hashrate(value: Any) -> float | None:
    """Parse numeric H/s or human-readable hashrate strings into H/s."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) and value >= 0 else None
    if not isinstance(value, str):
        return None
    match = HASHRATE_RE.match(value)
    if not match:
        return None
    amount, unit = float(match.group(1)), (match.group(2) or "H").upper()
    return amount * HASHRATE_UNITS[unit]


def _flatten(payload: Any) -> dict[str, Any]:
    """Collect keys from top-level and common single-level wrappers."""
    if not isinstance(payload, dict):
        return {}
    result: dict[str, Any] = {}
    for wrapper in (None, "data", "pool", "miner", "result", "stats"):
        node = payload if wrapper is None else payload.get(wrapper)
        if isinstance(node, dict):
            result.update(node)
    return result


def _pick(flat: dict[str, Any], *names: str, default: Any = None) -> Any:
    lookup = {str(k).lower().replace("-", "_"): v for k, v in flat.items()}
    for name in names:
        value = lookup.get(name.lower().replace("-", "_"))
        if value is not None:
            return value
    return default


def normalize_pool_info(payload: Any) -> dict[str, Any]:
    """Normalize public-pool.io /api/pool/info into canonical fields."""
    flat = _flatten(payload)
    return {
        "hashrate_hs": parse_hashrate(_pick(flat, "hashrate", "pool_hashrate", "hashrate_hs", "hashRate")),
        "difficulty": _pick(flat, "difficulty", "network_difficulty", "current_difficulty"),
        "block_height": _pick(flat, "block_height", "height", "blockHeight"),
        "blocks_found": _pick(flat, "blocks_found", "blocksFound", "blocks", "total_blocks"),
        "miners_count": _pick(flat, "miners", "miners_count", "minersCount", "active_miners", "workers"),
        "luck": _pick(flat, "luck"),
        "pool_fee": _pick(flat, "fee", "pool_fee", "poolFee"),
        "payout_total_sats": _pick(flat, "payout_total", "total_payouts", "payoutTotal"),
        "raw": payload,
    }


def normalize_miner_stats(payload: Any) -> dict[str, Any]:
    """Normalize public-pool.io /api/miner/<address>/stats into canonical fields."""
    flat = _flatten(payload)
    workers = _pick(flat, "workers", "miners")
    return {
        "hashrate_hs": parse_hashrate(_pick(flat, "hashrate", "hashrate_hs", "hashRate", "hr")),
        "accepted_shares": _pick(flat, "accepted_shares", "acceptedShares", "shares", "accepted", "valid_shares"),
        "rejected_shares": _pick(flat, "rejected_shares", "rejectedShares", "rejected", "invalid_shares", default=0),
        "best_share": _pick(flat, "best_share", "bestShare", "bestshare", "best_share_difficulty"),
        "payout_total_sats": _pick(flat, "payout_total", "total_paid", "payouts_total", "payoutTotal"),
        "workers": workers,
        "raw": payload,
    }


class PoolClient:
    """Small, defensive HTTP client for public-pool.io."""

    def __init__(self, config: dict[str, Any], timeout: float = 12.0, retries: int = 2) -> None:
        self.base_url = config["pool"]["api_base_url"].rstrip("/")
        self.config = config
        self.timeout = timeout
        self.retries = max(0, retries)
        parsed = urlparse(self.base_url)
        if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise PoolError("pool.api_base_url must use https")

    def get_json(self, path: str) -> Any:
        url = self.base_url + path
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
                with urlopen(request, timeout=self.timeout) as response:
                    body = response.read(2 * 1024 * 1024)
                    return json.loads(body.decode("utf-8"))
            except HTTPError as exc:
                last_error = PoolError(f"HTTP {exc.code} from {url}: {exc.reason}")
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    break
            except (URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                last_error = PoolError(f"request to {url} failed: {exc}")
            if attempt < self.retries:
                time.sleep(0.5 * (2**attempt))
        raise last_error or PoolError(f"request to {url} failed")

    def pool_info(self) -> dict[str, Any]:
        return normalize_pool_info(self.get_json("/api/pool/info"))

    def miner_stats(self, address: str | None = None) -> dict[str, Any]:
        addr = address or self.config["address"]
        return normalize_miner_stats(self.get_json(f"/api/miner/{quote(addr, safe='')}/stats"))

    def miner_payouts(self, address: str | None = None) -> Any:
        """Best-effort payout listing; may be unsupported by the pool deployment."""
        addr = address or self.config["address"]
        try:
            return self.get_json(f"/api/miner/{quote(addr, safe='')}/payouts")
        except PoolError:
            return None

    def check_stratum(self, timeout: float = 10.0) -> dict[str, Any]:
        """Open a real Stratum V1 session and verify pool address authorization."""
        pool = self.config["pool"]
        protocol = pool["stratum_protocol"]
        host, port = pool["stratum_host"], pool["stratum_tls_port"] if pool["tls"] else pool["stratum_port"]
        username, password = stratum_username(self.config), pool["password"]
        result: dict[str, Any] = {
            "url": stratum_url(self.config, protocol="v1"),
            "protocol": protocol,
            "supported": protocol == "v1",
            "username": username,
            "host": host,
            "port": port,
            "connected": False,
            "subscribed": False,
            "authorized": False,
            "difficulty": None,
            "error": None,
        }
        if protocol == "v2":
            result["url"] = stratum_url(self.config, protocol="v2")
            result["error"] = (
                "Stratum V2 requires a compatible SV2-capable miner; "
                "this built-in authorization check supports Stratum V1 only"
            )
            return result
        sock: socket.socket | None = None
        try:
            if pool["tls"]:
                context = ssl.create_default_context()
                sock = context.wrap_socket(socket.create_connection((host, port), timeout=timeout), server_hostname=host)
            else:
                sock = socket.create_connection((host, port), timeout=timeout)
            sock.settimeout(timeout)
            result["connected"] = True
            stream = sock.makefile("rwb", buffering=0)

            def send(message: dict[str, Any]) -> None:
                stream.write((json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8"))

            def read_until(target_id: int) -> dict[str, Any] | None:
                for _ in range(30):
                    raw = stream.readline()
                    if not raw:
                        break
                    try:
                        msg = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if msg.get("method") == "mining.set_difficulty" and msg.get("params"):
                        result["difficulty"] = msg["params"][0]
                    if msg.get("id") == target_id:
                        return msg
                return None

            send({"id": 1, "method": "mining.subscribe", "params": ["virgin-btc-miner/0.1.0"]})
            sub = read_until(1)
            result["subscribed"] = bool(sub and sub.get("result") and not sub.get("error"))
            if not result["subscribed"]:
                result["error"] = f"mining.subscribe failed: {(sub or {}).get('error')}"
                return result
            send({"id": 2, "method": "mining.authorize", "params": [username, password]})
            auth = read_until(2)
            result["authorized"] = bool(auth and auth.get("result") is True and not auth.get("error"))
            if not result["authorized"]:
                result["error"] = f"mining.authorize failed: {(auth or {}).get('error') or (auth or {}).get('result')}"
        except (OSError, ssl.SSLError, TimeoutError) as exc:
            result["error"] = f"Stratum connection failed: {exc}"
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        return result
