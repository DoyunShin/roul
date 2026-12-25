import csv
import ipaddress
import json
import time
from collections.abc import Iterable, Iterator

from requests import get

import roul
import roul.asn
from roul.ip.prefix import PrefixTable


BGP_TOOLS_ASN_URL = "https://bgp.tools/asns.csv"
BGP_TOOLS_TABLE_URL = "https://bgp.tools/table.jsonl"
_ORIGINAL_UA = "ORGID orgdomain.net - orgmail@orgdomain.net"
_TIMEOUT = (10, 60)


def _read_lines(url: str, filename: str) -> Iterator[str]:
    if roul.DEBUG:
        with open(filename, encoding="utf-8") as source:
            yield from source
        return

    with get(url, headers={"User-Agent": roul.asn.UA}, stream=True, timeout=_TIMEOUT) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            yield line.decode("utf-8")


def update() -> None:
    """Replace the ASN and routing data after validating both feeds.

    Returns:
        None. Failed updates leave the previous snapshot in place.
    """
    if not roul.DEBUG and roul.asn.UA == _ORIGINAL_UA:
        raise ValueError("User-Agent has not been set. Please set it to a valid value before calling update()")

    names = _process_asn_data(_read_lines(BGP_TOOLS_ASN_URL, "asns.csv"))
    ipv4 = PrefixTable(32)
    ipv6 = PrefixTable(128)
    _process_table_data(_read_lines(BGP_TOOLS_TABLE_URL, "table.jsonl"), ipv4, ipv6)
    roul.asn._publish_snapshot(roul.asn._Snapshot(names, ipv4, ipv6, time.time()))


def _process_asn_data(lines: Iterable[str]) -> dict[int, str]:
    reader = csv.reader(lines, strict=True)
    header = next(reader, [])
    if [field.lower() for field in header[:2]] != ["asn", "name"]:
        raise ValueError("Invalid ASN header")

    names = {}
    for row in reader:
        if not row:
            continue
        if len(row) < 2 or not row[0].startswith("AS") or not row[0][2:].isdecimal() or not row[1].strip():
            raise ValueError(f"Invalid ASN record at line {reader.line_num}")
        asn = int(row[0][2:])
        if asn > 0xFFFFFFFF:
            raise ValueError(f"Invalid ASN number at line {reader.line_num}")
        names[asn] = row[1].replace("\n", "")
    if not names:
        raise ValueError("Empty ASN data")
    return names


def _process_table_data(iterator: Iterable[str], table_v4: PrefixTable, table_v6: PrefixTable) -> None:
    families = set()
    for number, row in enumerate(iterator, 1):
        if not row:
            continue
        try:
            record = json.loads(row)
            cidr = record["CIDR"]
            asn = record["ASN"]
            if not isinstance(cidr, str) or type(asn) is not int or not 0 <= asn <= 0xFFFFFFFF:
                raise ValueError("Invalid CIDR or ASN")
            table = table_v6 if ":" in cidr else table_v4
            table.add(cidr, asn)
            families.add(table.bit_length)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid routing record at line {number}") from exc
    if len(families) != 2:
        raise ValueError("Routing data must contain IPv4 and IPv6 routes")


def search_asn_as_ip(ipaddr: str) -> int:
    """
    Find the ASN of the given IP address.

    Args:
        ipaddr (str): The IP address to find the ASN of.

    Return:
        int: The ASN of the given IP address.
    """
    if not isinstance(ipaddr, str):
        raise TypeError("IP address must be a string")
    try:
        address = ipaddress.ip_address(ipaddr)
    except ValueError as exc:
        raise ValueError("Invalid IP address") from exc

    table = roul.asn.TABLE_IPV4 if address.version == 4 else roul.asn.TABLE_IPV6
    return table.search_best(address)

def search_asn_name(asn: int) -> str:
    """
    Search the name of the given ASN.
    """

    try:
        return roul.asn.ASNS[asn]
    except KeyError as exc:
        raise ValueError(f"ASN {asn} not found. It may need to update()") from exc
