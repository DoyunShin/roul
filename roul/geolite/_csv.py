import csv
import ipaddress
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from roul.ip.prefix import PrefixTable


EDITIONS = ("GeoLite2-City", "GeoLite2-Country", "GeoLite2-ASN")
_LOCALE_PATTERN = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?")
_COMMON_BLOCK_COLUMNS = {
    "network",
    "geoname_id",
    "registered_country_geoname_id",
    "represented_country_geoname_id",
    "is_anonymous_proxy",
    "is_satellite_provider",
}
_CITY_BLOCK_COLUMNS = _COMMON_BLOCK_COLUMNS | {"postal_code", "latitude", "longitude", "accuracy_radius"}
_LOCATION_COLUMNS = {
    "geoname_id",
    "locale_code",
    "continent_code",
    "continent_name",
    "country_iso_code",
    "country_name",
    "is_in_european_union",
}
_ASN_COLUMNS = {"network", "autonomous_system_number", "autonomous_system_organization"}
_INTEGER_COLUMNS = {
    "geoname_id",
    "registered_country_geoname_id",
    "represented_country_geoname_id",
    "accuracy_radius",
    "metro_code",
    "autonomous_system_number",
}
_FLOAT_COLUMNS = {"latitude", "longitude"}
_BOOLEAN_COLUMNS = {"is_anonymous_proxy", "is_satellite_provider", "is_anycast", "is_in_european_union"}


def _find_edition(directory: Path, edition: str | None) -> str:
    """Resolve an explicit edition or infer the only edition in a directory."""
    if edition is not None:
        if edition not in EDITIONS:
            raise ValueError(f"edition must be one of {', '.join(EDITIONS)}")
        return edition
    matches = [name for name in EDITIONS if any(directory.glob(f"{name}-Blocks-IPv*.csv"))]
    if len(matches) != 1:
        raise ValueError("CSV directory must contain exactly one GeoLite2 edition or edition must be specified")
    return matches[0]


@contextmanager
def _read_csv(path: Path, required: set[str]) -> Iterator[tuple[tuple[str, ...], Iterator[list[str]]]]:
    """Open and structurally validate one GeoLite CSV file."""
    try:
        source = path.open(encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise ValueError(f"Unable to read GeoLite CSV file: {path.name}") from exc
    with source:
        reader = csv.reader(source, strict=True)
        try:
            header = tuple(next(reader))
        except (StopIteration, csv.Error) as exc:
            raise ValueError(f"Invalid GeoLite CSV header: {path.name}") from exc
        if len(set(header)) != len(header) or not required.issubset(header):
            missing = sorted(required.difference(header))
            raise ValueError(f"Invalid GeoLite CSV columns in {path.name}: missing {', '.join(missing)}")
        try:
            yield header, reader
        except csv.Error as exc:
            raise ValueError(f"Invalid GeoLite CSV data in {path.name}") from exc


def _convert_value(name: str, value: str) -> Any:
    """Convert a GeoLite CSV value to its natural Python type."""
    if value == "":
        return None
    try:
        if name in _INTEGER_COLUMNS:
            return int(value)
        if name in _FLOAT_COLUMNS:
            return float(value)
        if name in _BOOLEAN_COLUMNS:
            if value not in ("0", "1"):
                raise ValueError
            return value == "1"
    except ValueError as exc:
        raise ValueError(f"Invalid value for GeoLite column {name}") from exc
    return value


def _convert_row(header: tuple[str, ...], row: tuple[str, ...]) -> dict[str, Any]:
    """Convert a compact CSV row to a result dictionary."""
    return {name: _convert_value(name, value) for name, value in zip(header, row) if value != ""}


class CSVDatabase:
    """Load an extracted GeoLite2 CSV directory for IP lookups."""

    def __init__(self, directory: Path, edition: str | None = None, locale: str = "en") -> None:
        if not isinstance(directory, Path):
            directory = Path(directory)
        if not directory.is_dir():
            raise ValueError("GeoLite CSV path must be a directory")
        if not isinstance(locale, str) or _LOCALE_PATTERN.fullmatch(locale) is None:
            raise ValueError("Invalid GeoLite locale")
        self.database_type = _find_edition(directory, edition)
        self._tables = {4: PrefixTable(32), 6: PrefixTable(128)}
        self._block_header: tuple[str, ...] = ()
        self._blocks: list[bytes] = []
        self._location_header: tuple[str, ...] = ()
        self._locations: dict[int, tuple[str, ...]] = {}
        self._closed = False
        if self.database_type != "GeoLite2-ASN":
            self._load_locations(directory, locale)
        self._load_blocks(directory)

    def _load_locations(self, directory: Path, locale: str) -> None:
        """Load and index the selected locations file."""
        path = directory / f"{self.database_type}-Locations-{locale}.csv"
        locations = {}
        with _read_csv(path, _LOCATION_COLUMNS) as (header, reader):
            index = header.index("geoname_id")
            locale_index = header.index("locale_code")
            for number, values in enumerate(reader, 2):
                if len(values) != len(header):
                    raise ValueError(f"Invalid GeoLite CSV row {number} in {path.name}")
                row = tuple(values)
                _convert_row(header, row)
                try:
                    identifier = int(row[index])
                except ValueError as exc:
                    raise ValueError(f"Invalid geoname_id in {path.name}") from exc
                if identifier in locations:
                    raise ValueError(f"Duplicate geoname_id in {path.name}: {identifier}")
                if row[locale_index] != locale:
                    raise ValueError(f"Unexpected locale in {path.name}")
                locations[identifier] = row
        self._location_header = header
        self._locations = locations

    def _load_blocks(self, directory: Path) -> None:
        """Load IPv4 and IPv6 block files into prefix indexes."""
        required = {
            "GeoLite2-ASN": _ASN_COLUMNS,
            "GeoLite2-City": _CITY_BLOCK_COLUMNS,
            "GeoLite2-Country": _COMMON_BLOCK_COLUMNS,
        }[self.database_type]
        for version, table in self._tables.items():
            path = directory / f"{self.database_type}-Blocks-IPv{version}.csv"
            with _read_csv(path, required) as (header, reader):
                if self._block_header and header != self._block_header:
                    raise ValueError("IPv4 and IPv6 GeoLite block columns must match")
                self._block_header = header
                for number, values in enumerate(reader, 2):
                    if len(values) != len(header):
                        raise ValueError(f"Invalid GeoLite CSV row {number} in {path.name}")
                    record = _convert_row(header, tuple(values))
                    for name in ("geoname_id", "registered_country_geoname_id", "represented_country_geoname_id"):
                        if name in record and record[name] not in self._locations:
                            raise ValueError(f"Missing location {record[name]} referenced by {path.name}")
                    # Keep one compact payload per network instead of millions of field objects.
                    payload = "\0".join(values)
                    if payload.count("\0") != len(header) - 1:
                        raise ValueError(f"Unexpected null byte in {path.name}")
                    table.add(record.get("network", ""), len(self._blocks), strict=True)
                    self._blocks.append(payload.encode())

    def lookup(self, ipaddr: str) -> dict[str, Any] | None:
        """Look up an IP address in the loaded CSV database.

        Args:
            ipaddr: IPv4 or IPv6 address.

        Returns:
            A dictionary containing the block row and linked location rows, or None when no network matches.
        """
        if self._closed:
            raise ValueError("GeoLite database is closed")
        try:
            address = ipaddress.ip_address(ipaddr)
        except ValueError as exc:
            raise ValueError("Invalid IP address") from exc
        try:
            row = self._blocks[self._tables[address.version].search_best(address)]
        except ValueError:
            return None
        result = _convert_row(self._block_header, tuple(row.decode().split("\0")))
        for column, key in (("geoname_id", "location"), ("registered_country_geoname_id", "registered_country"), ("represented_country_geoname_id", "represented_country")):
            identifier = result.get(column)
            if identifier is not None:
                result[key] = _convert_row(self._location_header, self._locations[identifier])
        return result

    def close(self) -> None:
        """Release references held by the database.

        Returns:
            None. Calling close repeatedly is safe.
        """
        if self._closed:
            return
        self._closed = True
        self._blocks.clear()
        self._locations.clear()
        self._tables.clear()
