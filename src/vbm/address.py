"""Bitcoin address validation (Base58Check + Bech32/Bech32m) using only stdlib.

Implements BIP-173 and BIP-350 checksum rules and BIP-141 witness program
length constraints so that a mistyped payout address is rejected before any
miner is ever started.
"""

from __future__ import annotations

import hashlib
import re

BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BECH32_CONST = 1
BECH32M_CONST = 0x2BC830A3
GEN = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)

WORKER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# (hrp, version byte) pairs per network.
P2PKH_VERSIONS = {"mainnet": 0x00, "testnet": 0x6F, "regtest": 0x6F}
P2SH_VERSIONS = {"mainnet": 0x05, "testnet": 0xC4, "regtest": 0xC4}
SEGWIT_HRPS = {"mainnet": "bc", "testnet": "tb", "regtest": "bcrt"}


class AddressError(ValueError):
    """Raised when a Bitcoin address or worker name is invalid."""


def _sha256d(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()[:4]


def _base58_decode(text: str) -> bytes:
    num = 0
    for char in text:
        try:
            num = num * 58 + BASE58_ALPHABET.index(char)
        except ValueError as exc:
            raise AddressError(f"invalid base58 character {char!r}") from exc
    # Big-endian byte representation without leading zero padding.
    decoded = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    leading_ones = len(text) - len(text.lstrip("1"))
    return b"\x00" * leading_ones + decoded


def _polymod(values: list[int]) -> int:
    chk = 1
    for value in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ value
        for idx, generator in enumerate(GEN):
            if (top >> idx) & 1:
                chk ^= generator
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data: list[int], frombits: int, tobits: int, pad: bool = True) -> list[int] | None:
    acc = 0
    bits = 0
    result: list[int] = []
    maxv = (1 << tobits) - 1
    for value in data:
        if value < 0 or (value >> frombits):
            return None
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            result.append((acc >> bits) & maxv)
    if pad:
        if bits:
            result.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        return None
    return result


def _decode_bech32(text: str) -> tuple[str, str, list[int]]:
    if any(ord(c) < 33 or ord(c) > 126 for c in text):
        raise AddressError("non-printable character in bech32 address")
    if text.lower() != text and text.upper() != text:
        raise AddressError("mixed case in bech32 address")
    if len(text) < 8 or len(text) > 90:
        raise AddressError("invalid bech32 address length")
    lowered = text.lower()
    pos = lowered.rfind("1")
    if pos < 1 or pos + 7 > len(lowered):
        raise AddressError("invalid bech32 separator")
    hrp = lowered[:pos]
    data = [BECH32_CHARSET.find(c) for c in lowered[pos + 1 :]]
    if -1 in data:
        raise AddressError("invalid bech32 character")
    checksum = _polymod(_hrp_expand(hrp) + data)
    if checksum == BECH32_CONST:
        spec = "bech32"
    elif checksum == BECH32M_CONST:
        spec = "bech32m"
    else:
        raise AddressError("invalid bech32 checksum")
    # First 5-bit group is the witness version; the rest encode the program bytes.
    groups = data[:-6]
    if not groups:
        raise AddressError("empty bech32 witness data")
    return hrp, spec, groups


def validate_address(address: str, network: str = "mainnet") -> tuple[str, str]:
    """Validate a Bitcoin address and return ``(normalized_address, address_type)``.

    ``address_type`` is one of ``p2pkh``, ``p2sh``, ``p2wpkh``, ``p2wsh``,
    ``p2tr`` or ``segwit-vN``.
    """
    if network not in SEGWIT_HRPS:
        raise AddressError(f"unsupported network {network!r}")
    if not isinstance(address, str) or not address or len(address) > 90:
        raise AddressError("address must be a non-empty string of at most 90 characters")
    if address.lower().startswith(("bc1", "tb1", "bcrt1")):
        hrp, spec, groups = _decode_bech32(address)
        if hrp != SEGWIT_HRPS[network]:
            raise AddressError(f"address hrp {hrp!r} does not match network {network!r}")
        version = groups[0]
        if version > 16:
            raise AddressError("invalid witness version")
        program = _convertbits(groups[1:], 5, 8, pad=False)
        if program is None:
            raise AddressError("invalid bech32 witness program encoding")
        if version == 0:
            if spec != "bech32":
                raise AddressError("witness v0 must use bech32 checksum")
            if len(program) not in (20, 32):
                raise AddressError("witness v0 program must be 20 or 32 bytes")
            return address.lower(), "p2wpkh" if len(program) == 20 else "p2wsh"
        if spec != "bech32m":
            raise AddressError("witness v1+ must use bech32m checksum")
        if not 2 <= len(program) <= 40:
            raise AddressError("witness program must be 2..40 bytes")
        if version == 1 and len(program) == 32:
            return address.lower(), "p2tr"
        return address.lower(), f"segwit-v{version}"

    if any(c in address for c in "0IOl") or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{25,34}", address):
        raise AddressError("invalid base58 address format")
    raw = _base58_decode(address)
    if len(raw) != 25:
        raise AddressError("invalid base58check payload length")
    payload, checksum = raw[:21], raw[21:]
    if _sha256d(payload) != checksum:
        raise AddressError("invalid base58check checksum")
    version_byte, digest = payload[0], payload[1:]
    if version_byte == P2PKH_VERSIONS[network]:
        return address, "p2pkh"
    if version_byte == P2SH_VERSIONS[network]:
        return address, "p2sh"
    raise AddressError(f"base58 version 0x{version_byte:02x} is not a {network} P2PKH/P2SH address")


def validate_worker_name(worker: str | None) -> str | None:
    """Validate an optional public-pool.io worker suffix (``<address>.<worker>``)."""
    if worker is None or worker == "":
        return None
    if not isinstance(worker, str) or not WORKER_RE.fullmatch(worker):
        raise AddressError("worker name must be 1..64 chars of [A-Za-z0-9_-]")
    return worker


def stratum_username(address: str, worker: str | None = None, network: str = "mainnet") -> str:
    """Build the public-pool.io Stratum username from a validated address."""
    normalized, _ = validate_address(address, network)
    clean_worker = validate_worker_name(worker)
    return f"{normalized}.{clean_worker}" if clean_worker else normalized
