"""Offline format/checksum validation of USDT deposit addresses per network.

A deposit address is the one value in the app where a mistake is unrecoverable: coins sent
to an address of another chain, or to a corrupted address, are lost. Bybit is the source of
the address, but we never show one to the user without checking it belongs to the network
the user picked. Validation is stdlib-only and fails closed.

    TRC20     base58check, 25 bytes, version byte 0x41 ("T..."), sha256d checksum
    BEP20     EVM: 0x + 40 hex; EIP-55 checksum enforced when the address is mixed-case
    ARBITRUM  same as BEP20 (Arbitrum One is EVM)
    TON       raw "wc:hex64" or user-friendly 48-char base64(url) with CRC16-XMODEM;
              the testnet-only flag is rejected
"""
from __future__ import annotations

import base64
import hashlib
import re

__all__ = ["AddressError", "is_valid_address", "keccak256", "validate_deposit_address"]


class AddressError(ValueError):
    pass


# ------------------------------------------------------------------ keccak-256
# Ethereum's Keccak (pre-NIST padding 0x01). hashlib.sha3_256 is NOT the same function.
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61],
        [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M64 = (1 << 64) - 1


def _rol(x: int, n: int) -> int:
    return ((x << n) | (x >> (64 - n))) & _M64 if n else x


def _keccak_f(a: list[list[int]]) -> None:
    for rc in _RC:
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                a[x][y] ^= d[x]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
        for x in range(5):
            for y in range(5):
                a[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y])
        a[0][0] ^= rc


def keccak256(data: bytes) -> bytes:
    rate = 136
    msg = bytearray(data) + b"\x01"
    msg += b"\x00" * (-len(msg) % rate)
    msg[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    for off in range(0, len(msg), rate):
        block = msg[off:off + rate]
        for i in range(rate // 8):
            a[i % 5][i // 5] ^= int.from_bytes(block[8 * i:8 * i + 8], "little")
        _keccak_f(a)
    out = b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))
    return out


# ------------------------------------------------------------------ per-chain checks
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_IDX = {ch: i for i, ch in enumerate(_B58)}


def _b58decode(s: str) -> bytes:
    n = 0
    for ch in s:
        if ch not in _B58_IDX:
            raise AddressError("недопустимый символ base58")
        n = n * 58 + _B58_IDX[ch]
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\x00" * pad + raw


def _check_tron(addr: str) -> None:
    if not (len(addr) == 34 and addr.startswith("T")):
        raise AddressError("адрес TRON должен начинаться с T и иметь 34 символа")
    raw = _b58decode(addr)
    if len(raw) != 25 or raw[0] != 0x41:
        raise AddressError("неверная структура адреса TRON")
    if hashlib.sha256(hashlib.sha256(raw[:21]).digest()).digest()[:4] != raw[21:]:
        raise AddressError("неверная контрольная сумма адреса TRON")


_EVM_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


def _check_evm(addr: str) -> None:
    if not _EVM_RE.match(addr):
        raise AddressError("EVM-адрес должен быть 0x + 40 hex-символов")
    body = addr[2:]
    if int(body, 16) == 0:
        raise AddressError("нулевой адрес")
    if body.lower() != body and body.upper() != body:  # mixed case => EIP-55 checksum present
        h = keccak256(body.lower().encode()).hex()
        for ch, hc in zip(body, h):
            if ch.isalpha() and (ch.isupper() != (int(hc, 16) >= 8)):
                raise AddressError("неверная контрольная сумма EIP-55")


_TON_RAW_RE = re.compile(r"^(0|-1):[0-9a-fA-F]{64}$")


def _crc16_xmodem(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def _check_ton(addr: str) -> None:
    if _TON_RAW_RE.match(addr):
        return
    if len(addr) != 48 or not re.fullmatch(r"[A-Za-z0-9_\-+/]{48}", addr):
        raise AddressError("адрес TON должен иметь 48 символов (EQ…/UQ…) или формат 0:hex")
    try:
        raw = base64.urlsafe_b64decode(addr.replace("+", "-").replace("/", "_"))
    except ValueError as exc:
        raise AddressError("адрес TON не декодируется") from exc
    if len(raw) != 36:
        raise AddressError("неверная длина адреса TON")
    tag, wc = raw[0], raw[1]
    if tag & 0x80:
        raise AddressError("это адрес тестовой сети TON")
    if tag not in (0x11, 0x51):
        raise AddressError("неверный тип адреса TON")
    if wc not in (0x00, 0xFF):
        raise AddressError("неверный workchain адреса TON")
    if _crc16_xmodem(raw[:34]) != int.from_bytes(raw[34:], "big"):
        raise AddressError("неверная контрольная сумма адреса TON")


_CHECKS = {"TRC20": _check_tron, "BEP20": _check_evm, "ARBITRUM": _check_evm, "TON": _check_ton}


def validate_deposit_address(network: str, address: str) -> str:
    """Return the trimmed address or raise AddressError. Unknown networks fail closed."""
    check = _CHECKS.get(network)
    if check is None:
        raise AddressError(f"нет правила проверки адреса для сети {network}")
    addr = (address or "").strip()
    if not addr:
        raise AddressError("пустой адрес")
    check(addr)
    return addr


def is_valid_address(network: str, address: str) -> bool:
    try:
        validate_deposit_address(network, address)
        return True
    except AddressError:
        return False
