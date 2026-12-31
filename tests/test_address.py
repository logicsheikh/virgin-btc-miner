import unittest

from vbm.address import AddressError, stratum_username, validate_address, validate_worker_name


class TestBitcoinAddress(unittest.TestCase):
    def test_bip173_bech32_p2wpkh(self):
        self.assertEqual(
            validate_address("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"),
            ("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4", "p2wpkh"),
        )
        self.assertEqual(
            validate_address("BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4"),
            ("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4", "p2wpkh"),
        )

    def test_bip173_bech32_p2wsh(self):
        self.assertEqual(
            validate_address("bc1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qccfmv3")[1],
            "p2wsh",
        )

    def test_bip350_bech32m_p2tr(self):
        self.assertEqual(
            validate_address("bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr")[1],
            "p2tr",
        )

    def test_project_payout_wallet(self):
        self.assertEqual(
            validate_address("bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs"),
            ("bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs", "p2wpkh"),
        )

    def test_base58check_addresses(self):
        self.assertEqual(validate_address("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")[1], "p2pkh")
        self.assertEqual(validate_address("3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy")[1], "p2sh")

    def test_invalid_addresses(self):
        invalid = [
            "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5",  # bad checksum
            "bc1Qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4",  # mixed case
            "tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx",  # testnet hrp on mainnet
            "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNb",  # bad base58check checksum
            "0OIl",  # invalid base58 alphabet
            "not-an-address",
            "",
        ]
        for address in invalid:
            with self.subTest(address=address), self.assertRaises(AddressError):
                validate_address(address)

    def test_worker_name_and_stratum_username(self):
        self.assertIsNone(validate_worker_name(None))
        self.assertEqual(validate_worker_name("worker1"), "worker1")
        for bad in ("bad worker", "../etc", "a" * 65, "x;rm"):
            with self.subTest(bad=bad), self.assertRaises(AddressError):
                validate_worker_name(bad)
        self.assertEqual(
            stratum_username("bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs", "worker1"),
            "bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs.worker1",
        )


if __name__ == "__main__":
    unittest.main()
