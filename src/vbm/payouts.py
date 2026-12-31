"""On-chain payout verification for the configured public-pool.io payout address."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from . import state
from .pool import PoolClient, PoolError

USER_AGENT = "virgin-btc-miner/0.1.0"


class PayoutApiError(RuntimeError):
    """Raised when a blockchain explorer API cannot be queried."""


class MempoolClient:
    """Read-only client for mempool.space's public Bitcoin API."""

    def __init__(self, base_url: str, timeout: float = 12.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        if urlparse(self.base_url).scheme != "https":
            raise PayoutApiError("mempool_api_base must use https")

    def get_json(self, path: str) -> Any:
        url = self.base_url + path
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read(4 * 1024 * 1024).decode("utf-8"))
        except (URLError, HTTPError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise PayoutApiError(f"request to {url} failed: {exc}") from exc

    def address_txs(self, address: str) -> list[dict[str, Any]]:
        data = self.get_json(f"/api/address/{quote(address, safe='')}/txs")
        return data if isinstance(data, list) else []

    def tip_height(self) -> int | None:
        data = self.get_json("/api/blocks/tip/height")
        try:
            return int(data)
        except (TypeError, ValueError):
            return None


def extract_payouts(txs: list[dict[str, Any]], address: str, tip_height: int | None) -> list[dict[str, Any]]:
    """Extract net incoming payments to ``address`` from mempool.space tx objects."""
    payouts: list[dict[str, Any]] = []
    for tx in txs:
        if not isinstance(tx, dict):
            continue
        received = sum(
            int(output.get("value", 0))
            for output in (tx.get("vout") or [])
            if isinstance(output, dict) and output.get("scriptpubkey_address") == address
        )
        spent = sum(
            int((vin.get("prevout") or {}).get("value", 0))
            for vin in (tx.get("vin") or [])
            if isinstance(vin, dict) and (vin.get("prevout") or {}).get("scriptpubkey_address") == address
        )
        net = received - spent
        if net <= 0:
            continue
        status = tx.get("status") or {}
        confirmed = bool(status.get("confirmed"))
        block_height = status.get("block_height")
        confirmations = None
        if confirmed and isinstance(block_height, int) and tip_height is not None:
            confirmations = max(0, tip_height - block_height + 1)
        payouts.append(
            {
                "txid": tx.get("txid"),
                "amount_sats": net,
                "confirmed": confirmed,
                "block_height": block_height,
                "block_hash": status.get("block_hash"),
                "block_timestamp": status.get("block_time"),
                "confirmations": confirmations,
            }
        )
    payouts.sort(key=lambda p: (p["block_height"] or 0, p["amount_sats"]), reverse=True)
    return payouts


def verify_payouts(config: dict[str, Any], state_dir: str = "state", timeout: float = 12.0) -> dict[str, Any]:
    """Cross-check on-chain payments to the payout address against pool statistics."""
    address = config["address"]
    errors: list[str] = []
    report: dict[str, Any] = {
        "address": address,
        "checked_at": state.utc_now_iso(),
        "tip_height": None,
        "payout_count": 0,
        "total_confirmed_sats": 0,
        "total_unconfirmed_sats": 0,
        "new_payouts": [],
        "payouts": [],
        "pool_stats": None,
        "pool_payouts": None,
        "errors": errors,
    }

    payout_api = config["monitor"]["payout_api"]
    if payout_api == "mempool.space":
        client = MempoolClient(config["monitor"]["mempool_api_base"], timeout=timeout)
        try:
            report["tip_height"] = client.tip_height()
            txs = client.address_txs(address)
            report["payouts"] = extract_payouts(txs, address, report["tip_height"])
            report["payout_count"] = len(report["payouts"])
            report["total_confirmed_sats"] = sum(
                p["amount_sats"] for p in report["payouts"] if p["confirmed"]
            )
            report["total_unconfirmed_sats"] = sum(
                p["amount_sats"] for p in report["payouts"] if not p["confirmed"]
            )
        except PayoutApiError as exc:
            errors.append(str(exc))
    elif payout_api != "none":
        errors.append(f"unsupported payout_api {payout_api!r}")

    try:
        pool_client = PoolClient(config, timeout=timeout)
        report["pool_stats"] = pool_client.miner_stats(address)
        report["pool_payouts"] = pool_client.miner_payouts(address)
    except PoolError as exc:
        errors.append(f"pool payout cross-check unavailable: {exc}")

    previous = state.read_json(state.ensure_dir(state_dir) / "payouts.json", default={}) or {}
    known: set[str] = set(previous.get("known_txids", []))
    current_txids = {p["txid"] for p in report["payouts"] if p.get("txid")}
    report["new_payouts"] = [p for p in report["payouts"] if p.get("txid") and p["txid"] not in known]
    report["new_payouts"] = sorted(report["new_payouts"], key=lambda p: p.get("block_timestamp") or 0)
    state.write_json_atomic(
        state.ensure_dir(state_dir) / "payouts.json",
        {
            "address": address,
            "updated_at": report["checked_at"],
            "known_txids": sorted(current_txids | known),
            "total_confirmed_sats": report["total_confirmed_sats"],
        },
    )
    return report
