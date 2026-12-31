import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from vbm.config import load_config
from vbm.miner import _extract_hashrate, _parse_cgminer_response, cpuminer_api, get_miner_status

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.json"


class DummyResponse:
    def __init__(self, body: bytes):
        self._body = io.BytesIO(body)

    def read(self, _size: int = -1) -> bytes:
        return self._body.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._body.close()


class TestMiner(unittest.TestCase):
    def setUp(self):
        self.config = load_config(EXAMPLE)

    def test_parse_cgminer_json(self):
        payload = {"STATUS": [{"Status": "S"}], "SUMMARY": [{"GHS av": 12.5, "Accepted": 100, "Rejected": 2}]}
        parsed = _parse_cgminer_response(json.dumps(payload))
        self.assertEqual(parsed["SUMMARY"][0]["Accepted"], 100)

    def test_parse_cgminer_text(self):
        text = "STATUS=S,Code=0,Msg=...\nSUMMARY\nElapsed=120, GHS av=3.25, Accepted=10, Rejected=1\n"
        parsed = _parse_cgminer_response(text)
        self.assertEqual(parsed["SUMMARY"][0]["GHS AV"], "3.25")
        self.assertEqual(parsed["SUMMARY"][0]["ACCEPTED"], "10")

    def test_extract_hashrate(self):
        self.assertEqual(_extract_hashrate({"GHS av": 12.5}), 12.5e9)
        self.assertEqual(_extract_hashrate({"MHS av": 250}), 250e6)
        self.assertIsNone(_extract_hashrate({"Elapsed": 100}))

    def test_cgminer_api_via_mock(self):
        summary = {"STATUS": [{"Status": "S"}], "SUMMARY": [{"GHS av": 4.2, "Accepted": 77, "Rejected": 3}]}
        pools = {"POOLS": [{"URL": "stratum+tcp://public-pool.io:3333", "Status": "Alive"}]}
        with patch("vbm.miner._send_command", side_effect=[json.dumps(summary), json.dumps(pools)]):
            status = get_miner_status(self.config)
        self.assertTrue(status["reachable"])
        self.assertEqual(status["hashrate_hs"], 4.2e9)
        self.assertEqual(status["accepted_shares"], 77)
        self.assertEqual(status["rejected_shares"], 3)
        self.assertEqual(status["active_pool"], "stratum+tcp://public-pool.io:3333")

    def test_cpuminer_api_via_mock(self):
        payload = {"MHS av": 500.0, "Accepted": 12, "Rejected": 0, "URL": "stratum+tcp://public-pool.io:3333", "CPUs": 4}
        with patch("vbm.miner.urlopen", return_value=DummyResponse(json.dumps(payload).encode())):
            status = cpuminer_api("127.0.0.1", 4048)
        self.assertEqual(status["api"], "cpuminer")
        self.assertEqual(status["hashrate_hs"], 500e6)
        self.assertEqual(status["devices"], 4)

    def test_unreachable_local_miner(self):
        with patch("vbm.miner._send_command", side_effect=OSError("connection refused")):
            status = get_miner_status(self.config)
        self.assertFalse(status["reachable"])
        self.assertIn("unreachable", status["error"])


if __name__ == "__main__":
    unittest.main()
