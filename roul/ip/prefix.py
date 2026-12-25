import socket
import struct
import ipaddress


class PrefixTable:
    def __init__(self, bit_length: int) -> None:
        self.bit_length = bit_length
        self._prefixes: dict[int, dict[int, int]] = {}
        self._ordered: list[tuple[int, dict[int, int]]] = []

    def add(self, cidr: str, asn: int) -> None:
        """Store a route, replacing any previous ASN for the same prefix.

        Args:
            cidr: Network or host address.
            asn: Autonomous system number.

        Returns:
            None.
        """
        bit_length = self.bit_length
        if '/' in cidr:
            ip_str, prefix_str = cidr.split('/', 1)
            prefixlen = int(prefix_str)
        else:
            ip_str = cidr
            prefixlen = bit_length

        if bit_length == 32:
            try:
                ip_int = struct.unpack("!I", socket.inet_aton(ip_str))[0]
            except OSError:
                ip_int = int(ipaddress.IPv4Address(ip_str))
        else:
            try:
                ip_int = int.from_bytes(socket.inet_pton(socket.AF_INET6, ip_str), "big")
            except OSError:
                ip_int = int(ipaddress.IPv6Address(ip_str))

        # Preserve the original bit-string slice bounds.
        if not 0 <= prefixlen <= bit_length:
            prefixlen = slice(prefixlen).indices(bit_length)[1]
        shift = bit_length - prefixlen
        bucket = self._prefixes.get(shift)
        if bucket is None:
            bucket = self._prefixes[shift] = {}
            # Fewer host bits means a more specific route.
            self._ordered = sorted(self._prefixes.items())
        bucket[ip_int >> shift] = asn

    def search_best(self, ip_addr: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> int:
        """Find the most specific route for an address.

        Args:
            ip_addr: Address to look up.

        Returns:
            The matching ASN.

        Raises:
            ValueError: If the address is invalid or no route matches.
        """
        if isinstance(ip_addr, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
            ip_int = int(ip_addr)
        else:
            ip_int = int(ipaddress.ip_address(ip_addr))
        if ip_int.bit_length() > self.bit_length:
            ip_int &= (1 << self.bit_length) - 1
        for shift, bucket in self._ordered:
            asn = bucket.get(ip_int >> shift, -1)
            if asn != -1:
                return asn
        raise ValueError("No match found")
