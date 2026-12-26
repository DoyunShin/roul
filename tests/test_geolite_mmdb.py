import struct
import tempfile
import unittest
from pathlib import Path
from typing import Any

from roul.geolite._mmdb import MMDB


_MARKER = b"\xab\xcd\xefMaxMind.com"


def _encode_size(data_type: int, size: int) -> bytes:
    prefix = b""
    encoded_type = data_type
    if data_type > 7:
        encoded_type = 0
        prefix = bytes((data_type - 7,))
    if size < 29:
        return bytes(((encoded_type << 5) | size,)) + prefix
    if size < 285:
        return bytes(((encoded_type << 5) | 29,)) + prefix + bytes((size - 29,))
    raise ValueError("Test value is too large")


def _encode(value: Any) -> bytes:
    if isinstance(value, str):
        payload = value.encode()
        return _encode_size(2, len(payload)) + payload
    if type(value) is bool:
        return _encode_size(14, int(value))
    if isinstance(value, bytes):
        return _encode_size(4, len(value)) + value
    if isinstance(value, float):
        return _encode_size(3, 8) + struct.pack(">d", value)
    if type(value) is int:
        size = max(1, (value.bit_length() + 7) // 8)
        data_type = 6 if size <= 4 else 9
        return _encode_size(data_type, size) + value.to_bytes(size, "big")
    if isinstance(value, list):
        return _encode_size(11, len(value)) + b"".join(_encode(item) for item in value)
    if isinstance(value, dict):
        return _encode_size(7, len(value)) + b"".join(_encode(key) + _encode(item) for key, item in value.items())
    raise TypeError(value)


def _encode_node(left: int, right: int, record_size: int) -> bytes:
    if record_size == 24:
        return left.to_bytes(3, "big") + right.to_bytes(3, "big")
    if record_size == 28:
        middle = ((left >> 24) << 4) | (right >> 24)
        return (left & 0xFFFFFF).to_bytes(3, "big") + bytes((middle,)) + (right & 0xFFFFFF).to_bytes(3, "big")
    return left.to_bytes(4, "big") + right.to_bytes(4, "big")


def _make_mmdb(*, database_type: str = "GeoLite2-Country", build_epoch: int = 1_700_000_000, record_size: int = 28, ip_version: int = 6, record: bytes | None = None) -> bytes:
    address = 0x01010101
    width = 32 if ip_version == 4 else 128
    bits = [(address >> shift) & 1 for shift in range(width - 1, -1, -1)]
    node_count = width
    data_pointer = node_count + 16
    nodes = []
    for index, bit in enumerate(bits):
        selected = data_pointer if index == width - 1 else index + 1
        left, right = (selected, node_count) if bit == 0 else (node_count, selected)
        nodes.append(_encode_node(left, right, record_size))
    if record is None:
        record = _encode({
            "country": {"iso_code": "US", "names": {"en": "United States"}},
            "city": {"names": {"en": "Example"}},
            "location": {"latitude": 1.25, "accuracy_radius": 20},
            "traits": {"is_anonymous_proxy": False},
            "subdivisions": [{"iso_code": "CA"}],
        })
    metadata = {
        "node_count": node_count,
        "record_size": record_size,
        "ip_version": ip_version,
        "database_type": database_type,
        "languages": ["en"],
        "binary_format_major_version": 2,
        "binary_format_minor_version": 0,
        "build_epoch": build_epoch,
        "description": {"en": "Synthetic test database"},
    }
    return b"".join(nodes) + b"\0" * 16 + record + _MARKER + _encode(metadata)


def make_mmdb(database_type: str = "GeoLite2-Country", build_epoch: int = 1_700_000_000, *, record: dict | None = None) -> bytes:
    """Build a synthetic MMDB containing a record for 1.1.1.1."""
    return _make_mmdb(database_type=database_type, build_epoch=build_epoch, record=_encode(record) if record is not None else None)


class MMDBTests(unittest.TestCase):
    def open_data(self, data: bytes) -> MMDB:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "test.mmdb"
        path.write_bytes(data)
        reader = MMDB(path)
        self.addCleanup(reader.close)
        return reader

    def test_reads_supported_node_sizes_and_nested_records(self) -> None:
        for record_size in (24, 28, 32):
            with self.subTest(record_size=record_size):
                reader = self.open_data(_make_mmdb(record_size=record_size))
                record = reader.lookup("1.1.1.1")
                self.assertEqual(reader.database_type, "GeoLite2-Country")
                self.assertEqual(reader.build_epoch, 1_700_000_000)
                self.assertEqual(record["country"]["iso_code"], "US")
                self.assertEqual(record["subdivisions"][0]["iso_code"], "CA")
                self.assertEqual(record["location"]["latitude"], 1.25)
                self.assertIsNone(reader.lookup("1.1.1.2"))

    def test_reads_ipv4_only_and_ipv4_in_ipv6_database(self) -> None:
        for version in (4, 6):
            with self.subTest(version=version):
                reader = self.open_data(_make_mmdb(ip_version=version))
                self.assertEqual(reader.lookup("1.1.1.1")["city"]["names"]["en"], "Example")
                if version == 6:
                    self.assertEqual(reader.lookup("::101:101")["country"]["iso_code"], "US")
                self.assertIsNone(reader.lookup("2001:db8::1"))

    def test_database_metadata_and_lifecycle(self) -> None:
        reader = self.open_data(make_mmdb("GeoLite2-City", 123))
        self.assertEqual(reader.database_type, "GeoLite2-City")
        self.assertEqual(reader.build_epoch, 123)
        reader.close()
        reader.close()
        with self.assertRaisesRegex(ValueError, "closed"):
            reader.lookup("1.1.1.1")

    def test_rejects_malformed_files_and_pointers(self) -> None:
        valid = make_mmdb()
        cases = {
            "empty": b"",
            "marker": valid.replace(_MARKER, b"bad marker"),
            "metadata": valid[:-1],
            "separator": valid[:128 * 7] + b"x" + valid[128 * 7 + 1:],
            "cyclic pointer": _make_mmdb(record=b"\x20\x00"),
            "outside pointer": _make_mmdb(record=b"\x38\xff\xff\xff\xff"),
        }
        for name, data in cases.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                reader = self.open_data(data)
                reader.lookup("1.1.1.1")

    def test_rejects_invalid_addresses(self) -> None:
        reader = self.open_data(make_mmdb())
        with self.assertRaisesRegex(ValueError, "Invalid IP"):
            reader.lookup("invalid")


if __name__ == "__main__":
    unittest.main()
