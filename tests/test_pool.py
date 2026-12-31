import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from vbm.config import load_config
from vbm.pool import PoolClient, PoolError, normalize_miner_stats, normalize_pool_info, parse_hashrate

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.json"


class DummyResponse:
    def __init__(self, body: bytes):
        self._body = io.BytesIO(body)

    def read(self, size: int = -1) -> bytes:
        return self._body.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._body.close()


class FakeSocket:
    def __init__(self, messages: list[dict]):
        self.messages = iter(messages)
        self.written: list[str] = []
        self.closed = False

    def settimeout(self, _timeout):
        return None

    def makefile(self, mode, buffering=0):
        return self

    def write(self, data: bytes):
        self.written.append(data.decode())

    def readline(self) -> bytes:
        try:
            return (json.dumps(next(self.messages)) + "\n").encode()
        except StopIteration:
            return b""

    def close(self):
        self.closed = True


class TestPool(unittest.TestCase):
    def setUp(self):
        self.config = load_config(EXAMPLE)

    def test_parse_hashrate(self):
        self.assertEqual(parse_hashrate("1.5 TH/s"), 1.5e12)
        self.assertEqual(parse_hashrate("500 GH/s"), 5e11)
        self.assertEqual(parse_hashrate("2.5 MH/s"), 2.5e6)
        self.assertEqual(parse_hashrate(1234), 1234.0)
        self.assertIsNone(parse_hashrate("nonsense"))
        self.assertIsNone(parse_hashrate(None))

    def test_normalize_pool_info(self):
        norm = normalize_pool_info({"data": {"hashrate": "10 TH/s", "blockHeight": 900000, "blocksFound": 12}})
        self.assertEqual(norm["hashrate_hs"], 1e13)
        self.assertEqual(norm["block_height"], 900000)
        self.assertEqual(norm["blocks_found"], 12)

    def test_normalize_miner_stats(self):
        norm = normalize_miner_stats({"hashrate": 1e9, "acceptedShares": 42, "rejectedShares": 1, "bestShare": 1234})
        self.assertEqual(norm["hashrate_hs"], 1e9)
        self.assertEqual(norm["accepted_shares"], 42)
        self.assertEqual(norm["rejected_shares"], 1)
        self.assertEqual(norm["best_share"], 1234)

    def test_client_pool_info(self):
        client = PoolClient(self.config, retries=0)
        with patch("vbm.pool.urlopen", return_value=DummyResponse(b'{"hashrate": "2 TH/s", "height": 900001}')):
            info = client.pool_info()
        self.assertEqual(info["hashrate_hs"], 2e12)
        self.assertEqual(info["block_height"], 900001)

    def test_client_http_error(self):
        from urllib.error import HTTPError
        client = PoolClient(self.config, retries=0)
        with patch("vbm.pool.urlopen", side_effect=HTTPError("https://public-pool.io", 404, "Not Found", {}, None)):
            with self.assertRaises(PoolError):
                client.pool_info()

    def test_check_stratum_success(self):
        messages = [
            {"id": 1, "result": [["mining.notify", "abc"], "8", 4], "error": None},
            {"id": None, "method": "mining.set_difficulty", "params": [123456]},
            {"id": 2, "result": True, "error": None},
        ]
        fake = FakeSocket(messages)
        with patch("vbm.pool.socket.create_connection", return_value=fake):
            result = PoolClient(self.config).check_stratum()
        self.assertTrue(result["connected"])
        self.assertTrue(result["subscribed"])
        self.assertTrue(result["authorized"])
        self.assertEqual(result["difficulty"], 123456)
        self.assertEqual(json.loads(fake.written[1])["params"][0], "bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs.worker1")
        self.assertTrue(fake.closed)

    def test_check_stratum_rejected(self):
        fake = FakeSocket([
            {"id": 1, "result": [[], "8", 4], "error": None},
            {"id": 2, "result": False, "error": None},
        ])
        with patch("vbm.pool.socket.create_connection", return_value=fake):
            result = PoolClient(self.config).check_stratum()
        self.assertFalse(result["authorized"])
        self.assertIsNotNone(result["error"])

    def test_check_stratum_v2_is_explicitly_unsupported(self):
        self.config["pool"]["stratum_protocol"] = "v2"
        with patch("vbm.pool.socket.create_connection", side_effect=AssertionError("must not open a V1 socket")):
            result = PoolClient(self.config).check_stratum()
        self.assertFalse(result["supported"])
        self.assertFalse(result["authorized"])
        self.assertIn("V1 only", result["error"])
        self.assertTrue(result["url"].startswith("stratum2+tcp://"))


if __name__ == "__main__":
    unittest.main()
