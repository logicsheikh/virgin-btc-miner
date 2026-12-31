"""Built-in Stratum V1 SHA-256d CPU miner (stdlib only).

Useful for verifying the full public-pool.io mining pipeline on Ubuntu without
an external binary or secrets: real subscribe/authorize, real block headers,
real double-SHA256 hashing, and real mining.submit share submissions.

CPU hashing is far too slow to earn Bitcoin payouts at current difficulty;
point ``miner.kind`` at ``cgminer``/``bfminer`` with an ASIC for real production
mining. See docs/SETUP.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import select
import signal
import socket
import ssl
import sys
import time
import uuid
from typing import Any

from . import state
from .config import load_config, stratum_url, stratum_username

DIFFICULTY_ONE_TARGET = 0x00000000FFFF0000000000000000000000000000000000000000000000000000
HASH_BURST = 20000
IDLE_SELECT_SECONDS = 0.05


class CpuMinerError(RuntimeError):
    """Raised on unrecoverable Stratum protocol errors."""


def merkle_root_from_notify(coinbase1: str, extranonce1: str, extranonce2: str,
                            coinbase2: str, branches: list[str]) -> bytes:
    """Assemble the coinbase transaction and fold the Stratum merkle branch."""
    coinbase = bytes.fromhex(coinbase1 + extranonce1 + extranonce2 + coinbase2)
    root = hashlib.sha256(hashlib.sha256(coinbase).digest()).digest()
    for branch in branches:
        sibling = bytes.fromhex(branch)
        root = hashlib.sha256(hashlib.sha256(root + sibling).digest()).digest()
    return root


def build_header(job: dict[str, Any], root: bytes, nonce: int) -> bytes:
    """Build the 80-byte Bitcoin block header for a Stratum notify job."""
    version = bytes.fromhex(job["version"])[:4].ljust(4, b"\x00")
    prevhash = bytes.fromhex(job["prevhash"])
    ntime = bytes.fromhex(job["ntime"])
    nbits = bytes.fromhex(job["nbits"])
    return version + prevhash + root + ntime + nbits + nonce.to_bytes(4, "little")


def target_for_difficulty(difficulty: float) -> int:
    if difficulty <= 0:
        raise CpuMinerError("pool assigned non-positive difficulty")
    return int(DIFFICULTY_ONE_TARGET / difficulty)


def double_sha256_header(header: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(header).digest()).digest()


class StratumConnection:
    """Line-oriented Stratum V1 TCP/TLS connection with a small read buffer."""

    def __init__(self, host: str, port: int, *, tls: bool = False, timeout: float = 15.0) -> None:
        self.host, self.port, self.tls, self.timeout = host, port, tls, timeout
        self.sock: socket.socket | None = None
        self.buffer = bytearray()
        self.next_id = 1

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        sock.settimeout(None)
        if self.tls:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
        self.sock = sock
        self.buffer.clear()

    def send(self, message: dict[str, Any]) -> int:
        if self.sock is None:
            raise CpuMinerError("not connected")
        msg_id = message.get("id", self.next_id)
        if "id" not in message:
            self.next_id += 1
        payload = (json.dumps({**message, "id": msg_id}, separators=(",", ":")) + "\n").encode("utf-8")
        self.sock.sendall(payload)
        return msg_id

    def read_messages(self, wait: float = IDLE_SELECT_SECONDS) -> list[dict[str, Any]]:
        if self.sock is None:
            return []
        messages: list[dict[str, Any]] = []
        deadline = time.monotonic() + wait
        while True:
            idx = self.buffer.find(b"\n")
            if idx >= 0:
                line = bytes(self.buffer[:idx]).strip()
                del self.buffer[: idx + 1]
                if line:
                    try:
                        messages.append(json.loads(line.decode("utf-8")))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                readable, _, _ = select.select([self.sock], [], [], remaining)
            except (OSError, ValueError) as exc:
                raise CpuMinerError(f"socket error: {exc}") from exc
            if not readable:
                break
            try:
                chunk = self.sock.recv(65536)
            except OSError as exc:
                raise CpuMinerError(f"connection dropped: {exc}") from exc
            if not chunk:
                raise CpuMinerError("connection closed by pool")
            self.buffer.extend(chunk)
        return messages

    def wait_for(self, msg_id: int, timeout: float = 15.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        notifications: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            for msg in self.read_messages(wait=0.2):
                if msg.get("id") == msg_id:
                    return msg
                notifications.append(msg)
            if not notifications:
                continue
        raise CpuMinerError(f"timed out waiting for Stratum response id={msg_id}")

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


class CpuMiner:
    def __init__(self, config: dict[str, Any], state_dir: str = "state", *, max_hashes: int | None = None) -> None:
        self.config = config
        self.state_dir = state_dir
        self.max_hashes = max_hashes
        self.session_id = uuid.uuid4().hex
        self.username = stratum_username(config)
        self.password = config["pool"]["password"]
        self.url = stratum_url(config, protocol="v1")
        self.host = config["pool"]["stratum_host"]
        self.port = config["pool"]["stratum_tls_port"] if config["pool"]["tls"] else config["pool"]["stratum_port"]
        self.stop_requested = False
        self.hashes = 0
        self.accepted = 0
        self.rejected = 0
        self.started_at = time.monotonic()
        self.last_status_at = 0.0
        self.difficulty = 1.0
        self.extranonce1 = ""
        self.extranonce2_size = 4
        self.extranonce2_counter = 0
        self.job: dict[str, Any] | None = None
        self.last_error: str | None = None

    def request_stop(self, _signum: int, _frame: Any) -> None:
        self.stop_requested = True

    def status(self, running: bool) -> dict[str, Any]:
        elapsed = max(0.001, time.monotonic() - self.started_at)
        return {
            "session_id": self.session_id,
            "updated_at": state.utc_now_iso(),
            "running": running,
            "api": "cpu-python",
            "reachable": running,
            "hashrate_hs": self.hashes / elapsed,
            "hashes": self.hashes,
            "accepted_shares": self.accepted,
            "rejected_shares": self.rejected,
            "active_pool": self.url,
            "job_id": (self.job or {}).get("job_id"),
            "difficulty": self.difficulty,
            "error": self.last_error,
        }

    def write_status(self, running: bool) -> None:
        state.write_json_atomic(state.ensure_dir(self.state_dir) / "cpu-miner.json", self.status(running))

    def write_session_event(self, event: str, **details: Any) -> None:
        state.append_session_event(
            self.state_dir,
            {
                "session_id": self.session_id,
                "event": event,
                "address": self.config["address"],
                "worker_name": self.config.get("worker_name"),
                "miner": self.config["miner"]["kind"],
                "pool": self.url,
                **details,
            },
        )

    def _handle_message(self, conn: StratumConnection, msg: dict[str, Any],
                        waiting: set[int], responses: dict[int, dict[str, Any]]) -> None:
        method = msg.get("method")
        if method == "mining.set_difficulty":
            params = msg.get("params") or []
            if params:
                self.difficulty = float(params[0])
                return
        if method == "mining.notify":
            params = msg.get("params") or []
            if len(params) >= 9:
                self.job = {
                    "job_id": params[0],
                    "prevhash": params[1],
                    "coinbase1": params[2],
                    "coinbase2": params[3],
                    "branches": params[4],
                    "version": params[5],
                    "nbits": params[6],
                    "ntime": params[7],
                    "clean_jobs": params[8],
                }
            return
        if method == "mining.ping" and msg.get("id") is not None:
            conn.send({"id": msg["id"], "result": [], "error": None})
            return
        if msg.get("id") in waiting:
            responses[msg["id"]] = msg
            waiting.discard(msg["id"])

    def _session(self, conn: StratumConnection) -> None:
        conn.connect()
        waiting: set[int] = set()
        responses: dict[int, dict[str, Any]] = {}

        sub_id = conn.send({"method": "mining.subscribe", "params": ["virgin-btc-miner/0.1.0"]})
        waiting.add(sub_id)
        auth_id = conn.send({"method": "mining.authorize", "params": [self.username, self.password]})
        waiting.add(auth_id)

        deadline = time.monotonic() + 15.0
        while sub_id in waiting or auth_id in waiting:
            if time.monotonic() > deadline or self.stop_requested:
                raise CpuMinerError("Stratum subscribe/authorize timed out")
            for msg in conn.read_messages(wait=0.2):
                self._handle_message(conn, msg, waiting, responses)

        sub, auth = responses[sub_id], responses[auth_id]
        if sub.get("error") or not sub.get("result"):
            raise CpuMinerError(f"mining.subscribe rejected: {sub.get('error')}")
        if auth.get("error") or auth.get("result") is not True:
            raise CpuMinerError(f"mining.authorize rejected: {auth.get('error') or auth.get('result')}")

        result = sub["result"]
        if not isinstance(result, list) or len(result) < 3:
            raise CpuMinerError("unexpected mining.subscribe result shape")
        self.extranonce1 = str(result[1])
        self.extranonce2_size = max(1, min(8, int(result[2])))
        self.last_error = None
        self.write_session_event("authorized", username=self.username)
        print(f"[cpu-miner] authorized {self.username} on {self.url} (extranonce2_size={self.extranonce2_size})", flush=True)

        while not self.stop_requested and (self.max_hashes is None or self.hashes < self.max_hashes):
            for msg in conn.read_messages(wait=IDLE_SELECT_SECONDS):
                self._handle_message(conn, msg, waiting, responses)
            job = self.job
            if job is None:
                continue
            self._mine_burst(conn, job, waiting, responses)
            now = time.monotonic()
            if now - self.last_status_at >= 10.0:
                self.last_status_at = now
                self.write_status(running=True)

    def _mine_burst(self, conn: StratumConnection, job: dict[str, Any],
                    waiting: set[int], responses: dict[int, dict[str, Any]]) -> None:
        self.extranonce2_counter = (self.extranonce2_counter + 1) % (1 << (8 * self.extranonce2_size))
        extranonce2 = self.extranonce2_counter.to_bytes(self.extranonce2_size, "little").hex()
        root = merkle_root_from_notify(
            job["coinbase1"], self.extranonce1, extranonce2, job["coinbase2"], job["branches"]
        )
        header = build_header(job, root, 0)
        target = target_for_difficulty(self.difficulty)
        base = hashlib.sha256(header[:64])
        tail_without_nonce = header[64:76]
        limit = HASH_BURST
        if self.max_hashes is not None:
            limit = min(limit, max(1, self.max_hashes - self.hashes))

        for nonce in range(limit):
            first = base.copy()
            first.update(tail_without_nonce + nonce.to_bytes(4, "little"))
            digest = hashlib.sha256(first.digest()).digest()
            self.hashes += 1
            if int.from_bytes(digest, "little") <= target:
                nonce_hex = nonce.to_bytes(4, "little").hex()
                sub_id = conn.send({
                    "method": "mining.submit",
                    "params": [self.username, job["job_id"], extranonce2, job["ntime"], nonce_hex],
                })
                waiting.add(sub_id)
                print(f"[cpu-miner] submitted share nonce={nonce_hex} difficulty={self.difficulty:g}", flush=True)
                self._drain_response(conn, sub_id, waiting, responses)
                if self.max_hashes is not None and self.hashes >= self.max_hashes:
                    return

    def _drain_response(self, conn: StratumConnection, msg_id: int,
                        waiting: set[int], responses: dict[int, dict[str, Any]]) -> None:
        deadline = time.monotonic() + 5.0
        while msg_id not in responses and time.monotonic() < deadline:
            for msg in conn.read_messages(wait=0.2):
                self._handle_message(conn, msg, waiting, responses)
        response = responses.pop(msg_id, None)
        if response and response.get("result") is True:
            self.accepted += 1
            self.write_session_event(
                "share",
                result="accepted",
                accepted_shares=self.accepted,
                rejected_shares=self.rejected,
            )
            print(f"[cpu-miner] share accepted (total={self.accepted}, rejected={self.rejected})", flush=True)
        else:
            self.rejected += 1
            self.write_session_event(
                "share",
                result="rejected",
                accepted_shares=self.accepted,
                rejected_shares=self.rejected,
                error=(response or {}).get("error"),
            )
            print(f"[cpu-miner] share rejected: {(response or {}).get('error')}", flush=True)

    def run(self) -> int:
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)
        backoff = 2.0
        self.write_session_event(
            "session_start",
            username=self.username,
        )
        try:
            while not self.stop_requested and (self.max_hashes is None or self.hashes < self.max_hashes):
                conn = StratumConnection(self.host, self.port, tls=self.config["pool"]["tls"])
                try:
                    self._session(conn)
                    backoff = 2.0
                except CpuMinerError as exc:
                    self.last_error = str(exc)
                    print(f"[cpu-miner] {exc}; retrying in {backoff:.0f}s", file=sys.stderr, flush=True)
                    self.write_status(running=False)
                    deadline = time.monotonic() + backoff
                    while not self.stop_requested and time.monotonic() < deadline:
                        time.sleep(min(0.5, deadline - time.monotonic()))
                    backoff = min(60.0, backoff * 2)
                finally:
                    conn.close()
        finally:
            self.write_status(running=False)
            self.write_session_event(
                "session_end",
                result="stopped" if self.stop_requested else "exited",
                hashes=self.hashes,
                accepted_shares=self.accepted,
                rejected_shares=self.rejected,
                last_error=self.last_error,
            )
        return 0


def run_cpu_miner(config_path: str = "/etc/virgin-btc-miner/config.json", state_dir: str = "/var/lib/virgin-btc-miner",
                  *, max_hashes: int | None = None) -> int:
    config = load_config(config_path)
    return CpuMiner(config, state_dir, max_hashes=max_hashes).run()
