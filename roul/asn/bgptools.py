import roul
import roul.ip.prefix
import roul.asn


from requests import get
import ipaddress
import json
import time
import csv


BGP_TOOLS_ASN_URL = "https://bgp.tools/asns.csv"
BGP_TOOLS_TABLE_URL = "https://bgp.tools/table.jsonl"
_ORIGINAL_UA = "ORGID orgdomain.net - orgmail@orgdomain.net"

def update():
    if not roul.DEBUG and roul.asn.UA == _ORIGINAL_UA:
        raise ValueError("User-Agent has not been set. Please set it to a valid value before calling update()")

    new_asns: dict[int, str] = {}
    new_table_ipv4 = roul.ip.prefix.PrefixTable(bit_length=32)
    new_table_ipv6 = roul.ip.prefix.PrefixTable(bit_length=128)

    if roul.DEBUG:
        try:
            print("DEBUG: Local data loaded.")
            with open("asns.csv", "r") as f:
                _process_asn_data(f, new_asns)
            
            with open("table.jsonl", "r") as f:
                _process_table_data(f, new_table_ipv4, new_table_ipv6)
        except FileNotFoundError as e:
            print(f"DEBUG: File not found: {e}")
            raise
    else:
        with get(BGP_TOOLS_ASN_URL, headers={"User-Agent": roul.asn.UA}, stream=True) as r:
            _process_asn_data(r.iter_lines(decode_unicode=True), new_asns)

        with get(BGP_TOOLS_TABLE_URL, headers={"User-Agent": roul.asn.UA}, stream=True) as r:
            _process_table_data(r.iter_lines(decode_unicode=True), new_table_ipv4, new_table_ipv6)

    roul.asn.ASNS = new_asns
    roul.asn.TABLE_IPV4 = new_table_ipv4
    roul.asn.TABLE_IPV6 = new_table_ipv6
    roul.asn.UPDATED_AT = time.time()

def _process_asn_data(iterator, asns_dict):
    iterator = iter(iterator)
    try:
        next(iterator) # Skip header
    except StopIteration:
        return

    reader = csv.reader(iterator)
    for row in reader:
        if not row: continue
        try:
            asns_dict[int(row[0][2:])] = row[1].replace("\n", "")
        except Exception as e:
            print(f"Warning: Skipping invalid ASN line -> {row} ({e})")

def _process_table_data(iterator, table_v4, table_v6):
    for row in iterator:
        if not row: continue
        try:
            record = json.loads(row)
            cidr = record["CIDR"]
            asn = record["ASN"]

            if ":" in cidr:
                table_v6.add(cidr, asn)
            else:
                table_v4.add(cidr, asn)
            
        except Exception as e:
            print(f"Warning: Skipping invalid line -> {row} ({e})")
            raise e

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

    if asn not in roul.asn.ASNS:
        raise ValueError(f"ASN {asn} not found. It may need to update()")

    return roul.asn.ASNS[asn]
