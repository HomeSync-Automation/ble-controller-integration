"""Encode and authenticate Telink SmartLight GATT messages."""

from collections.abc import Mapping
from hmac import compare_digest

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

UUID_PREFIX = "00010203-0405-0607-0809-0a0b0c0d"
SERVICE_UUID = UUID_PREFIX + "1910"
STATUS_UUID = UUID_PREFIX + "1911"
COMMAND_UUID = UUID_PREFIX + "1912"
PAIR_UUID = UUID_PREFIX + "1914"
MANUFACTURER_ID = 0x0211
ALL_NODES = 0xFFFF
POWER = 0xD0
DIM = 0xFA
SET_TIMER = 0xF8
CANCEL_TIMER = 0xF9


def _xor(left: bytes, right: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(left, right, strict=True))


def credentials(mesh: str, password: str) -> bytes:
    """XOR the zero-padded UTF-8 credentials."""
    name = mesh.encode()
    secret = password.encode()
    if not all(1 <= len(field) <= 16 and b"\x00" not in field for field in (name, secret)):
        raise ValueError("Gebruik 1–16 UTF-8-bytes per meshveld.")
    return _xor(name.ljust(16, b"\x00"), secret.ljust(16, b"\x00"))


def _aes(key: bytes, block: bytes) -> bytes:
    cipher = Cipher(algorithms.AES128(key[::-1]), modes.ECB()).encryptor()
    return (cipher.update(block[::-1]) + cipher.finalize())[::-1]


def login_request(key: bytes, challenge: bytes) -> bytes:
    return b"\x0c" + challenge + _aes(challenge.ljust(16, b"\x00"), key)[:8]


def session_key(key: bytes, challenge: bytes, answer: bytes) -> bytes:
    if len(answer) < 17 or answer[0] != 0x0D:
        raise ValueError("De lichtstreng weigert de mesh-login.")
    remote = answer[1:9]
    if not compare_digest(answer[9:17], _aes(remote.ljust(16, b"\x00"), key)[:8]):
        raise ValueError("Het ontvangen loginbewijs komt niet overeen.")
    return _aes(key, challenge + remote)


def _tag(key: bytes, nonce: bytes, payload: bytes) -> bytes:
    first = _aes(key, nonce + bytes([len(payload)]) + bytes(7))
    return _aes(key, _xor(first, payload.ljust(16, b"\x00")))[:2]


def _crypt_payload(key: bytes, nonce: bytes, payload: bytes) -> bytes:
    stream = _aes(key, b"\x00" + nonce + bytes(7))
    return _xor(payload, stream[: len(payload)])


def command(key: bytes, mac: bytes, sequence: int, address: int, opcode: int, param: int) -> bytes:
    """Encode a command for a mesh node, group or broadcast address."""
    header = sequence.to_bytes(3, "little")
    nonce = mac[::-1][:4] + b"\x01" + header
    payload = address.to_bytes(2, "little") + bytes((opcode | 0xC0, 0x11, 0x02, param)) + bytes(9)
    return header + _tag(key, nonce, payload) + _crypt_payload(key, nonce, payload)


def status_report(key: bytes, mac: bytes, packet: bytes) -> dict[int, tuple[int, int]]:
    """Return raw status and brightness for nodes in an authenticated report."""
    if len(packet) != 20:
        return {}
    nonce = mac[::-1][:3] + packet[:5]
    payload = _crypt_payload(key, nonce, packet[7:])
    if not compare_digest(packet[5:7], _tag(key, nonce, payload)) or payload[:3] != b"\xdc\x11\x02":
        return {}
    nodes = {}
    for offset in (3, 7):
        node, status, brightness = payload[offset : offset + 3]
        if node == 0 or (node == 0xFF and brightness == 0xFF):
            break
        nodes[node] = status, brightness
    return nodes


def advertised_node(manufacturer_data: Mapping[int, bytes]) -> int | None:
    """Get a node address from the manufacturer's BLE advertising data."""
    data = manufacturer_data.get(MANUFACTURER_ID)
    if data is None or len(data) < 11:
        return None
    return int.from_bytes(data[9:11], "little") or None
