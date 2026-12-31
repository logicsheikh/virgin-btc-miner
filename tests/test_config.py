import copy
import json
import tempfile
import unittest
from pathlib import Path

from vbm.config import ConfigError, assert_valid, load_config, redacted, stratum_url, stratum_username, validate_config
from vbm.miner_cmd import build_miner_argv, render_env_lines

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.json"


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.config = load_config(EXAMPLE)

    def test_example_config_valid(self):
        self.assertEqual(validate_config(self.config), [])
        self.assertEqual(self.config["address"], "bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs")
        self.assertEqual(stratum_username(self.config), "bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs.worker1")

    def test_load_missing_file(self):
        with self.assertRaises(ConfigError):
            load_config("/nonexistent/config.json")

    def test_invalid_address_and_worker(self):
        bad = copy.deepcopy(self.config)
        bad["address"] = "bc1invalid"
        bad["worker_name"] = "bad name"
        errors = validate_config(bad)
        self.assertTrue(any("address:" in e for e in errors))
        self.assertTrue(any("worker_name:" in e for e in errors))

    def test_loopback_only_api_bind(self):
        bad = copy.deepcopy(self.config)
        bad["miner"]["api_bind"] = "0.0.0.0:4028"
        self.assertTrue(any("loopback" in e for e in validate_config(bad)))

    def test_invalid_numeric_and_port_fields(self):
        bad = copy.deepcopy(self.config)
        bad["pool"]["stratum_port"] = 70000
        bad["monitor"]["max_rejected_ratio"] = 1.5
        bad["monitor"]["interval_seconds"] = 10
        errors = validate_config(bad)
        self.assertEqual(len(errors), 3)

    def test_assert_valid_raises(self):
        bad = copy.deepcopy(self.config)
        bad["schema_version"] = 99
        with self.assertRaises(ConfigError):
            assert_valid(bad)

    def test_stratum_urls(self):
        self.assertEqual(stratum_url(self.config), "stratum+tcp://public-pool.io:3333")
        self.assertEqual(stratum_url(self.config, tls=True), "stratum+ssl://public-pool.io:4333")
        v2 = stratum_url(self.config, protocol="v2")
        self.assertTrue(v2.startswith("stratum2+tcp://public-pool.io:23330/"))

    def test_v2_requires_custom_sv2_miner(self):
        v2 = copy.deepcopy(self.config)
        v2["pool"]["stratum_protocol"] = "v2"
        self.assertTrue(any("Stratum V2 requires miner.kind='custom'" in e for e in validate_config(v2)))

        v2["miner"]["kind"] = "custom"
        v2["miner"]["extra_args"] = ["--pool", "{stratum_url}", "--user", "{username}"]
        self.assertEqual(validate_config(v2), [])
        argv = build_miner_argv(v2)
        self.assertEqual(argv[2], stratum_url(v2))
        self.assertEqual(argv[4], stratum_username(v2))

    def test_redacted(self):
        self.assertEqual(redacted(self.config)["pool"]["password"], "***")
        self.assertEqual(self.config["pool"]["password"], "x")

    def test_miner_argv_variants(self):
        cg = build_miner_argv(self.config)
        self.assertEqual(cg[0], self.config["miner"]["binary"])
        self.assertIn("stratum+tcp://public-pool.io:3333", cg)
        self.assertIn("bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs.worker1", cg)
        self.assertIn("--api-allow", cg)

        bf = copy.deepcopy(self.config)
        bf["miner"]["kind"] = "bfminer"
        self.assertIn("-o", build_miner_argv(bf))

        cpu = copy.deepcopy(self.config)
        cpu["miner"]["kind"] = "cpuminer"
        cpu["miner"]["api_bind"] = "127.0.0.1:4048"
        self.assertIn("--api-bind", build_miner_argv(cpu))

        custom = copy.deepcopy(self.config)
        custom["miner"]["kind"] = "custom"
        custom["miner"]["extra_args"] = ["-o", "{stratum_url}", "-u", "{username}", "-p", "{password}"]
        self.assertEqual(
            build_miner_argv(custom)[1:],
            ["-o", "stratum+tcp://public-pool.io:3333", "-u", "bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs.worker1", "-p", "x"],
        )

    def test_render_env_lines(self):
        env = render_env_lines(self.config, build_miner_argv(self.config))
        self.assertEqual(env["VBM_BTC_ADDRESS"], self.config["address"])
        self.assertEqual(json.loads(env["VBM_MINER_ARGV"])[0], self.config["miner"]["binary"])


if __name__ == "__main__":
    unittest.main()
