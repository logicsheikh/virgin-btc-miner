import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vbm.config import load_config
from vbm.monitor import EXIT_CRITICAL, EXIT_HEALTHY, EXIT_WARNING, collect, evaluate_health, run_monitor

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.json"


def healthy_local():
    return {
        "reachable": True,
        "hashrate_hs": 10e9,
        "accepted_shares": 100,
        "rejected_shares": 0,
        "active_pool": "stratum+tcp://public-pool.io:3333",
    }


class TestMonitor(unittest.TestCase):
    def setUp(self):
        self.config = load_config(EXAMPLE)

    def test_healthy(self):
        alerts = evaluate_health(
            self.config,
            {"hashrate_hs": 10e9},
            {"accepted_shares": 100},
            healthy_local(),
            True,
            {"authorized": True},
        )
        self.assertEqual(alerts, [])

    def test_critical_conditions(self):
        alerts = evaluate_health(self.config, None, None, {"reachable": False, "error": "down"}, False, None)
        codes = {a["code"] for a in alerts}
        self.assertIn("POOL_API_UNREACHABLE", codes)
        self.assertIn("LOCAL_MINER_UNREACHABLE", codes)
        self.assertIn("MINER_SERVICE_INACTIVE", codes)
        self.assertTrue(all(a["severity"] == "critical" for a in alerts))

    def test_warnings(self):
        local = healthy_local()
        local["rejected_shares"] = 30  # 23% rejected
        local["active_pool"] = "stratum+tcp://evil.example:3333"
        alerts = evaluate_health(self.config, {"hashrate_hs": 10e9}, {"accepted_shares": 0}, local, True)
        codes = {a["code"] for a in alerts}
        self.assertEqual(codes, {"HIGH_REJECT_RATIO", "ACTIVE_POOL_MISMATCH", "NO_ACCEPTED_SHARES"})
        self.assertTrue(all(a["severity"] == "warning" for a in alerts))

    def test_v2_auth_probe_limitation_is_warning(self):
        alerts = evaluate_health(
            self.config,
            {"hashrate_hs": 10e9},
            {"accepted_shares": 100},
            healthy_local(),
            True,
            {"authorized": False, "supported": False, "error": "V2 probe unavailable"},
        )
        self.assertEqual([alert["code"] for alert in alerts], ["STRATUM_CHECK_UNSUPPORTED"])
        self.assertEqual(alerts[0]["severity"], "warning")

    def test_low_hashrate(self):
        local = healthy_local()
        local["hashrate_hs"] = 10.0
        alerts = evaluate_health(self.config, {"hashrate_hs": 10.0}, {"accepted_shares": 10}, local, True)
        self.assertIn("LOW_HASHRATE", {a["code"] for a in alerts})

    def test_pool_only_ignores_local_miner(self):
        with (
            patch("vbm.monitor.PoolClient.pool_info", return_value={"hashrate_hs": 5e12}),
            patch("vbm.monitor.PoolClient.miner_stats", return_value={"accepted_shares": 0}),
            patch("vbm.monitor.get_miner_status", side_effect=AssertionError("should not be called")),
            patch("vbm.monitor.systemd_is_active", side_effect=AssertionError("should not be called")),
        ):
            report = collect(self.config, pool_only=True)
        self.assertEqual([a["code"] for a in report["alerts"]], ["NO_ACCEPTED_SHARES"])
        self.assertIsNone(report["systemd_active"])
        self.assertEqual(report["local_miner"]["api"], "pool-only")

    def test_collect_and_persistence(self):
        with (
            patch("vbm.monitor.PoolClient.pool_info", return_value={"hashrate_hs": 5e12}),
            patch("vbm.monitor.PoolClient.miner_stats", return_value={"accepted_shares": 42}),
            patch("vbm.monitor.get_miner_status", return_value=healthy_local()),
            patch("vbm.monitor.systemd_is_active", return_value=True),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                report, code = run_monitor(self.config, tmp)
                self.assertEqual(code, EXIT_HEALTHY)
                self.assertEqual(report["status"], "healthy")
                saved = json.loads((Path(tmp) / "report.json").read_text())
                self.assertEqual(saved["status"], "healthy")
                self.assertEqual((Path(tmp) / "monitor.jsonl").read_text().count("\n"), 1)
                session_events = (Path(tmp) / "sessions.jsonl").read_text()
                self.assertIn('"event":"snapshot"', session_events)
                self.assertIn('"accepted_shares":100', session_events)

    def test_collect_critical(self):
        with (
            patch("vbm.monitor.PoolClient.pool_info", side_effect=RuntimeError("offline")),
            patch("vbm.monitor.PoolClient.miner_stats", side_effect=RuntimeError("offline")),
            patch("vbm.monitor.get_miner_status", return_value={"reachable": False, "error": "refused"}),
            patch("vbm.monitor.systemd_is_active", return_value=False),
        ):
            report = collect(self.config)
        self.assertEqual(report["status"], "critical")
        self.assertEqual(EXIT_CRITICAL, 2)
        self.assertEqual(EXIT_WARNING, 1)


if __name__ == "__main__":
    unittest.main()
