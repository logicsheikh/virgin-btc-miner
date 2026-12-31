import hashlib
import json
import tempfile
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
    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(message)
        return 99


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
            pending = {99: {"id": 99, "result": True, "error": None}}
            miner._mine_burst(conn, sample_job(), pending)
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
