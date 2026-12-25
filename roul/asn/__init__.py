from .bgptools import update, search_asn_name, search_asn_as_ip
import roul.ip.prefix

ASNS: dict[int, str] = {}
TABLE_IPV4: roul.ip.prefix.PrefixTable = roul.ip.prefix.PrefixTable(bit_length=32)
TABLE_IPV6: roul.ip.prefix.PrefixTable = roul.ip.prefix.PrefixTable(bit_length=128)
UPDATED_AT: float = 0
UA = "ORGID orgdomain.net - orgmail@orgdomain.net"
