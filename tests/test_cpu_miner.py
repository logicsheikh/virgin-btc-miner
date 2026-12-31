import hashlib
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from vbm.config import load_config
from vbm.cpu_miner import (
    DIFFICULTY_ONE_TARGET,
    CpuMiner,
    build_header,
    merkle_root_from_notify,
    stratum_url,
    stratum_username,
    target_for_difficulty,
)
from vbm.miner import cpu_python_status

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.json"


def sample_job():
    return {
        "job_id": "job-1",
        "prevhash": "00" * 32,
        "coinbase1": "0100000001" + "00" * 20,
        "coinbase2": "ffffffff0100f2052a01000000",
        "branches": ["11" * 32],
        "version": "20000000",
        "nbits": "1d00ffff",
        "ntime": "65a0b0c0",
        "clean_jobs": True,
    }


class FakeConnection:
    def __init__(self, accepted=True):
        self.sent = []
        self.accepted = accepted

    def send(self, message):
        self.sent.append(message)
        return 99

    def read_messages(self, wait=0.05):
        return [{"id": 99, "result": self.accepted, "error": None}]


class TestCpuMiner(unittest.TestCase):
    def setUp(self):
        self.config = load_config(EXAMPLE)

    def test_merkle_root_empty_branch(self):
        job = sample_job()
        root = merkle_root_from_notify(job["coinbase1"], "deadbeef", "01000000", job["coinbase2"], [])
        coinbase = bytes.fromhex(job["coinbase1"] + "deadbeef" + "01000000" + job["coinbase2"])
        self.assertEqual(root, hashlib.sha256(hashlib.sha256(coinbase).digest()).digest())

    def test_merkle_root_with_branch(self):
        job = sample_job()
        root = merkle_root_from_notify(job["coinbase1"], "deadbeef", "01000000", job["coinbase2"], job["branches"])
        coinbase = bytes.fromhex(job["coinbase1"] + "deadbeef" + "01000000" + job["coinbase2"])
        expected = hashlib.sha256(hashlib.sha256(coinbase).digest()).digest()
        expected = hashlib.sha256(hashlib.sha256(expected + bytes.fromhex(job["branches"][0])).digest()).digest()
        self.assertEqual(root, expected)

    def test_build_header_is_80_bytes(self):
        job = sample_job()
        root = b"\x42" * 32
        header = build_header(job, root, 12345)
        self.assertEqual(len(header), 80)
        self.assertEqual(header[:4], bytes.fromhex(job["version"]))
        self.assertEqual(header[4:36], bytes.fromhex(job["prevhash"]))
        self.assertEqual(header[36:68], root)
        self.assertEqual(header[68:72], bytes.fromhex(job["ntime"]))
        self.assertEqual(header[72:76], bytes.fromhex(job["nbits"]))
        self.assertEqual(header[76:80], (12345).to_bytes(4, "little"))

    def test_target_for_difficulty(self):
        self.assertEqual(target_for_difficulty(1), DIFFICULTY_ONE_TARGET)
        self.assertEqual(target_for_difficulty(2), DIFFICULTY_ONE_TARGET // 2)
        with self.assertRaises(Exception):
            target_for_difficulty(0)

    def test_mine_burst_submits_share(self):
        with tempfile.TemporaryDirectory() as tmp:
            miner = CpuMiner(self.config, tmp, max_hashes=1)
            miner.extranonce1 = "deadbeef"
            miner.extranonce2_size = 4
            miner.difficulty = 1e-100  # target > 2^256: first hash always qualifies
            conn = FakeConnection()
            waiting = set()
            responses = {}
            miner._mine_burst(conn, sample_job(), waiting, responses)
            self.assertEqual(miner.accepted, 1)
            self.assertEqual(miner.hashes, 1)
            self.assertEqual(len(conn.sent), 1)
            submit = conn.sent[0]
            self.assertEqual(submit["method"], "mining.submit")
            self.assertEqual(submit["params"][0], stratum_username(self.config))
            self.assertEqual(submit["params"][1], "job-1")
            self.assertEqual(len(submit["params"][2]), 8)
            self.assertEqual(len(submit["params"][4]), 8)
            self.assertEqual(miner.status(True)["active_pool"], stratum_url(self.config, protocol="v1"))

    def test_end_to_end_loopback_stratum_session(self):
        """Full subscribe -> authorize -> notify -> submit -> accepted over loopback."""
        import vbm.cpu_miner as cm

        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        received = {}

        def serve():
            conn, _ = server.accept()
            stream = conn.makefile("rwb")
            try:
                while True:
                    line = stream.readline()
                    if not line:
                        break
                    msg = json.loads(line)
                    method = msg.get("method")
                    if method == "mining.subscribe":
                        stream.write((json.dumps({"id": msg["id"], "result": [["mining.notify", "abc"], "deadbeef", 4], "error": None}) + "\n").encode())
                        stream.write((json.dumps({"id": None, "method": "mining.set_difficulty", "params": [1]}) + "\n").encode())
                        stream.write((json.dumps({"id": None, "method": "mining.notify", "params": [
                            "job-1", "00" * 32, "0100000001" + "00" * 20, "ffffffff0100f2052a01000000",
                            [], "20000000", "1d00ffff", "65a0b0c0", True,
                        ]}) + "\n").encode())
                    elif method == "mining.authorize":
                        received["auth"] = msg["params"]
                        stream.write((json.dumps({"id": msg["id"], "result": True, "error": None}) + "\n").encode())
                    elif method == "mining.submit":
                        received["submit"] = msg["params"]
                        stream.write((json.dumps({"id": msg["id"], "result": True, "error": None}) + "\n").encode())
                    stream.flush()
            except (ConnectionResetError, OSError):
                pass
            conn.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        cfg = load_config(EXAMPLE)
        cfg["pool"]["stratum_host"] = "127.0.0.1"
        cfg["pool"]["stratum_port"] = port
        cfg["pool"]["tls"] = False
        original = cm.target_for_difficulty
        cm.target_for_difficulty = lambda _difficulty: 1 << 256
        try:
            with tempfile.TemporaryDirectory() as tmp:
                miner = CpuMiner(cfg, tmp, max_hashes=1)
                code = miner.run()
                status = json.loads((Path(tmp) / "cpu-miner.json").read_text())
                events = [json.loads(line) for line in (Path(tmp) / "sessions.jsonl").read_text().splitlines()]
        finally:
            cm.target_for_difficulty = original
            server.close()
        self.assertEqual(code, 0)
        self.assertEqual(received["auth"], [stratum_username(cfg), "x"])
        self.assertEqual(received["submit"][0], stratum_username(cfg))
        self.assertEqual(received["submit"][1], "job-1")
        self.assertEqual(miner.accepted, 1)
        self.assertEqual(status["accepted_shares"], 1)
        self.assertFalse(status["running"])
        self.assertEqual([event["event"] for event in events], ["session_start", "authorized", "share", "session_end"])
        self.assertEqual(events[2]["result"], "accepted")
        self.assertEqual(events[2]["session_id"], status["session_id"])

    def test_cpu_python_status_fresh_and_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cpu-miner.json"
            fresh = {
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "running": True,
                "hashrate_hs": 500000.0,
                "accepted_shares": 3,
                "rejected_shares": 0,
                "active_pool": "stratum+tcp://public-pool.io:3333",
            }
            path.write_text(json.dumps(fresh))
            status = cpu_python_status(tmp)
            self.assertTrue(status["reachable"])
            self.assertEqual(status["hashrate_hs"], 500000.0)
            self.assertEqual(status["accepted_shares"], 3)

            fresh["updated_at"] = "2020-01-01T00:00:00Z"
            path.write_text(json.dumps(fresh))
            self.assertFalse(cpu_python_status(tmp)["reachable"])


if __name__ == "__main__":
    unittest.main()
