"""Read MaxMind DB files without third-party dependencies."""

from __future__ import annotations

import ipaddress
import mmap
import os
import struct
from pathlib import Path
from typing import Any


_METADATA_MARKER = b"\xab\xcd\xefMaxMind.com"
_METADATA_WINDOW = 128 * 1024
_MAX_DEPTH = 32
_MAX_COLLECTION_ITEMS = 100_000
_MAX_VALUE_BYTES = 16_843_036


class _Budget:
    """Track work performed while decoding one value."""

    def __init__(self) -> None:
        self.items = 0
        self.bytes = 0

    def consume(self, *, items: int = 0, size: int = 0) -> None:
        self.items += items
        self.bytes += size
        if self.items > _MAX_COLLECTION_ITEMS or self.bytes > _MAX_VALUE_BYTES:
            raise ValueError("MMDB value exceeds resource limits")


class MMDB:
    """Open a MaxMind DB file and look up IP address records.

    Args:
        path: Path to a MaxMind DB version 2 file.

    Raises:
        ValueError: If the file is empty, malformed, or unsupported.
        OSError: If the file cannot be opened or mapped.
    """

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._file = open(Path(path), "rb")
        self._mmap: mmap.mmap | None = None
        try:
            if os.fstat(self._file.fileno()).st_size == 0:
                raise ValueError("MMDB file is empty")
            self._mmap = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
            self._load_metadata()
        except Exception:
            self.close()
            raise

    def _load_metadata(self) -> None:
        data = self._require_open()
        marker_start = data.rfind(_METADATA_MARKER, max(0, len(data) - _METADATA_WINDOW))
        if marker_start < 0:
            raise ValueError("MMDB metadata marker not found")
        metadata_start = marker_start + len(_METADATA_MARKER)
        metadata, end = self._decode(metadata_start, metadata_start, len(data), _Budget(), 0, set())
        if end != len(data) or not isinstance(metadata, dict):
            raise ValueError("Invalid MMDB metadata")

        node_count = self._metadata_int(metadata, "node_count")
        record_size = self._metadata_int(metadata, "record_size")
        ip_version = self._metadata_int(metadata, "ip_version")
        major = self._metadata_int(metadata, "binary_format_major_version")
        minor = self._metadata_int(metadata, "binary_format_minor_version")
        build_epoch = self._metadata_int(metadata, "build_epoch")
        database_type = metadata.get("database_type")
        if not isinstance(database_type, str) or not database_type:
            raise ValueError("Invalid MMDB database_type")
        if node_count <= 0 or record_size not in (24, 28, 32) or ip_version not in (4, 6):
            raise ValueError("Unsupported MMDB search tree")
        if major != 2 or minor < 0 or build_epoch < 0:
            raise ValueError("Unsupported MMDB format version")

        node_size = record_size // 4
        tree_size = node_count * node_size
        data_start = tree_size + 16
        if tree_size < 0 or data_start > marker_start or data[tree_size:data_start] != b"\0" * 16:
            raise ValueError("Invalid MMDB data section")

        self.node_count = node_count
        self.record_size = record_size
        self.ip_version = ip_version
        self.database_type = database_type
        self.build_epoch = build_epoch
        self._node_size = node_size
        self._tree_size = tree_size
        self._data_start = data_start
        self._data_end = marker_start
        self._ipv4_start = self._find_ipv4_start() if ip_version == 6 else 0

    def _find_ipv4_start(self) -> int:
        """Find the IPv4 subtree reached through 96 zero bits."""
        node = 0
        for _ in range(96):
            if node >= self.node_count:
                break
            node = self._read_node(node, 0)
        return node

    @staticmethod
    def _metadata_int(metadata: dict[str, Any], name: str) -> int:
        value = metadata.get(name)
        if type(value) is not int:
            raise ValueError(f"Invalid MMDB {name}")
        return value

    def lookup(self, ip: str) -> dict[str, Any] | None:
        """Return the record matching an IP address.

        Args:
            ip: IPv4 or IPv6 address string.

        Returns:
            The decoded record, or ``None`` when the address has no record.

        Raises:
            ValueError: If the reader is closed, the address is invalid, or the
                database contains malformed data.
        """
        self._require_open()
        if not isinstance(ip, str):
            raise ValueError("Invalid IP address")
        try:
            address = ipaddress.ip_address(ip)
        except ValueError as exc:
            raise ValueError("Invalid IP address") from exc
        if self.ip_version == 4 and address.version == 6:
            return None
        bits = int(address)
        if address.version == 4:
            width = 32
            node = self._ipv4_start
        else:
            width = 128
            node = 0
        for shift in range(width - 1, -1, -1):
            if node >= self.node_count:
                break
            node = self._read_node(node, (bits >> shift) & 1)
        if node == self.node_count:
            return None
        if node < self.node_count + 16:
            raise ValueError("Invalid MMDB data pointer")
        target = self._tree_size + node - self.node_count
        if not self._data_start <= target < self._data_end:
            raise ValueError("MMDB data pointer is out of bounds")
        value, _ = self._decode(target, self._data_start, self._data_end, _Budget(), 0, set())
        if not isinstance(value, dict):
            raise ValueError("MMDB record must be a map")
        return value

    def _read_node(self, node: int, bit: int) -> int:
        data = self._require_open()
        offset = node * self._node_size
        raw = data[offset:offset + self._node_size]
        if len(raw) != self._node_size:
            raise ValueError("MMDB search node is out of bounds")
        if self.record_size == 24:
            start = bit * 3
            return int.from_bytes(raw[start:start + 3], "big")
        if self.record_size == 28:
            if bit == 0:
                return int.from_bytes(raw[:3], "big") | ((raw[3] & 0xF0) << 20)
            return int.from_bytes(raw[4:], "big") | ((raw[3] & 0x0F) << 24)
        start = bit * 4
        return int.from_bytes(raw[start:start + 4], "big")

    def _decode(self, offset: int, pointer_base: int, limit: int, budget: _Budget, depth: int, pointers: set[int]) -> tuple[Any, int]:
        if depth > _MAX_DEPTH:
            raise ValueError("MMDB value nesting is too deep")
        control = self._read(offset, 1, limit)[0]
        offset += 1
        data_type = control >> 5
        size = control & 0x1F

        if data_type == 1:
            pointer_size = (size >> 3) + 1
            prefix = size & 7
            raw = self._read(offset, pointer_size, limit)
            if pointer_size == 4:
                pointer = int.from_bytes(raw, "big")
            else:
                bases = (0, 2048, 526336)
                pointer = (prefix << (pointer_size * 8)) + int.from_bytes(raw, "big") + bases[pointer_size - 1]
            target = pointer_base + pointer
            if not pointer_base <= target < limit or target in pointers:
                raise ValueError("Invalid or cyclic MMDB pointer")
            if self._read(target, 1, limit)[0] >> 5 == 1:
                raise ValueError("MMDB pointer cannot reference another pointer")
            value, _ = self._decode(target, pointer_base, limit, budget, depth + 1, pointers | {target})
            return value, offset + pointer_size

        if data_type == 0:
            data_type = self._read(offset, 1, limit)[0] + 7
            offset += 1
        size, offset = self._decode_size(size, offset, limit)

        if data_type == 7:
            budget.consume(items=size * 2)
            result = {}
            for _ in range(size):
                key, offset = self._decode(offset, pointer_base, limit, budget, depth + 1, pointers)
                if not isinstance(key, str) or key in result:
                    raise ValueError("Invalid or duplicate MMDB map key")
                result[key], offset = self._decode(offset, pointer_base, limit, budget, depth + 1, pointers)
            return result, offset
        if data_type == 11:
            budget.consume(items=size)
            result = []
            for _ in range(size):
                value, offset = self._decode(offset, pointer_base, limit, budget, depth + 1, pointers)
                result.append(value)
            return result, offset
        if data_type == 14:
            if size not in (0, 1):
                raise ValueError("Invalid MMDB boolean")
            return bool(size), offset
        if data_type in (12, 13) or not 2 <= data_type <= 15:
            raise ValueError(f"Unsupported MMDB data type {data_type}")

        payload = self._read(offset, size, limit)
        budget.consume(size=size)
        end = offset + size
        if data_type == 2:
            try:
                return payload.decode("utf-8"), end
            except UnicodeDecodeError as exc:
                raise ValueError("Invalid MMDB UTF-8 value") from exc
        if data_type == 3:
            if size != 8:
                raise ValueError("Invalid MMDB double")
            return struct.unpack(">d", payload)[0], end
        if data_type == 4:
            return bytes(payload), end
        limits = {5: 2, 6: 4, 8: 4, 9: 8, 10: 16, 15: 4}
        if size > limits[data_type] or (data_type == 15 and size != 4):
            raise ValueError("Invalid MMDB numeric value")
        if data_type == 15:
            return struct.unpack(">f", payload)[0], end
        signed = data_type == 8 and size == 4
        return int.from_bytes(payload, "big", signed=signed), end

    def _decode_size(self, size: int, offset: int, limit: int) -> tuple[int, int]:
        if size < 29:
            return size, offset
        extra = size - 28
        raw = self._read(offset, extra, limit)
        bases = {1: 29, 2: 285, 3: 65821}
        return bases[extra] + int.from_bytes(raw, "big"), offset + extra

    def _read(self, offset: int, size: int, limit: int) -> bytes:
        data = self._require_open()
        if offset < 0 or size < 0 or offset + size > limit:
            raise ValueError("MMDB value is out of bounds")
        return data[offset:offset + size]

    def _require_open(self) -> mmap.mmap:
        if self._mmap is None:
            raise ValueError("MMDB reader is closed")
        return self._mmap

    def close(self) -> None:
        """Close the mapped database file. Repeated calls are safe.

        Returns:
            None.
        """
        if self._mmap is not None:
            self._mmap.close()
            self._mmap = None
        if not self._file.closed:
            self._file.close()
