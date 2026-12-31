import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vbm.config import load_config
from vbm.payouts import MempoolClient, extract_payouts, verify_payouts

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.json"
ADDR = "bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs"


def sample_txs():
    return [
        {
            "txid": "aa" * 32,
            "vin": [{"prevout": {"scriptpubkey_address": "bc1other", "value": 400000000}}],
            "vout": [{"scriptpubkey_address": ADDR, "value": 312500000}],
            "status": {"confirmed": True, "block_height": 900000, "block_time": 1735689600},
        },
        {
            "txid": "bb" * 32,
            "vin": [{"prevout": {"scriptpubkey_address": "bc1other", "value": 1000}}],
            "vout": [{"scriptpubkey_address": ADDR, "value": 500}],
            "status": {"confirmed": False},
        },
        {
            "txid": "cc" * 32,
            "vin": [{"prevout": {"scriptpubkey_address": ADDR, "value": 10000}}],
            "vout": [{"scriptpubkey_address": "bc1other", "value": 9900}],
            "status": {"confirmed": True, "block_height": 899990},
        },
    ]


class TestPayouts(unittest.TestCase):
    def setUp(self):
        self.config = load_config(EXAMPLE)

    def test_extract_payouts(self):
        payouts = extract_payouts(sample_txs(), ADDR, tip_height=900005)
        self.assertEqual(len(payouts), 2)
        self.assertEqual(payouts[0]["txid"], "aa" * 32)
        self.assertEqual(payouts[0]["amount_sats"], 312500000)
        self.assertEqual(payouts[0]["confirmations"], 6)
        self.assertEqual(payouts[1]["amount_sats"], 500)
        self.assertIsNone(payouts[1]["confirmations"])

    def test_verify_payouts_and_dedupe(self):
        with (
            patch.object(MempoolClient, "tip_height", return_value=900005),
            patch.object(MempoolClient, "address_txs", return_value=sample_txs()),
            patch("vbm.payouts.PoolClient.miner_stats", return_value={"accepted_shares": 42}),
            patch("vbm.payouts.PoolClient.miner_payouts", return_value=None),
            tempfile.TemporaryDirectory() as tmp,
        ):
            first = verify_payouts(self.config, tmp)
            self.assertEqual(first["total_confirmed_sats"], 312500000)
            self.assertEqual(first["total_unconfirmed_sats"], 500)
            self.assertEqual(len(first["new_payouts"]), 2)
            self.assertEqual(first["errors"], [])
            second = verify_payouts(self.config, tmp)
            self.assertEqual(second["new_payouts"], [])
            self.assertTrue((Path(tmp) / "payouts.json").is_file())

    def test_explorer_error_is_reported(self):
        from vbm.payouts import PayoutApiError
        with (
            patch.object(MempoolClient, "tip_height", side_effect=PayoutApiError("offline")),
            patch("vbm.payouts.PoolClient.miner_stats", return_value={}),
            patch("vbm.payouts.PoolClient.miner_payouts", return_value=None),
            tempfile.TemporaryDirectory() as tmp,
        ):
            report = verify_payouts(self.config, tmp)
        self.assertTrue(any("offline" in e for e in report["errors"]))


if __name__ == "__main__":
    unittest.main()
