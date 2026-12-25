import socket
import ipaddress


class PrefixTable:
    def __init__(self, bit_length: int) -> None:
        if not isinstance(bit_length, int) or bit_length not in (32, 128):
            raise ValueError("bit_length must be 32 or 128")
        self.bit_length = bit_length
        self._prefixes: dict[int, dict[int, int]] = {}
        self._ordered: list[tuple[int, dict[int, int]]] = []

    def add(self, cidr: str, asn: int, *, strict: bool = False) -> None:
        """Store a route, replacing any previous ASN for the same prefix.

        Args:
            cidr: Network or host address.
            asn: Autonomous system number.
            strict: Require a unique network prefix with no host bits set.

        Returns:
            None.

        Raises:
            ValueError: If the prefix or address family is invalid.
        """
        bit_length = self.bit_length
        if '/' in cidr:
            ip_str, prefix_str = cidr.split('/', 1)
            if not prefix_str.isascii() or not prefix_str.isdecimal():
                raise ValueError("Invalid prefix length")
            prefixlen = int(prefix_str)
        else:
            ip_str = cidr
            prefixlen = bit_length

        if not 0 <= prefixlen <= bit_length:
            raise ValueError(f"prefix length must be between 0 and {bit_length}")

        family = socket.AF_INET if bit_length == 32 else socket.AF_INET6
        try:
            packed = socket.inet_pton(family, ip_str)
        except OSError as exc:
            expected = "IPv4" if bit_length == 32 else "IPv6"
            raise ValueError(f"address must be a valid {expected} address") from exc
        ip_int = int.from_bytes(packed, "big")

        shift = bit_length - prefixlen
        key = ip_int >> shift
        if strict and ("/" not in cidr or (key << shift) != ip_int):
            raise ValueError("Expected a network prefix with no host bits set")
        bucket = self._prefixes.get(shift)
        if bucket is None:
            bucket = self._prefixes[shift] = {}
            # Fewer host bits means a more specific route.
            self._ordered = sorted(self._prefixes.items())
        elif strict and key in bucket:
            raise ValueError(f"Duplicate network: {cidr}")
        bucket[key] = asn

    def search_best(self, ip_addr: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> int:
        """Find the most specific route for an address.

        Args:
            ip_addr: Address to look up.

        Returns:
            The matching ASN.

        Raises:
            ValueError: If the address is invalid, has the wrong family, or no route matches.
        """
        if isinstance(ip_addr, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
            address = ip_addr
        else:
            address = ipaddress.ip_address(ip_addr)
        expected_version = 4 if self.bit_length == 32 else 6
        if address.version != expected_version:
            raise ValueError(f"address must be IPv{expected_version}")
        ip_int = int(address)
        for shift, bucket in self._ordered:
            asn = bucket.get(ip_int >> shift, -1)
            if asn != -1:
                return asn
        raise ValueError("No match found")
