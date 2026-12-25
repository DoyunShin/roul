
import ipaddress


def _parse_ip(ipaddr: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    try:
        if "/" in ipaddr:
            return ipaddress.ip_network(ipaddr)
        return ipaddress.ip_address(ipaddr)
    except ValueError:
        return None


def is_valid(ipaddr: str) -> bool:
    """Check whether an address or network is valid.

    Args:
        ipaddr: Address or strict network string.

    Returns:
        True if the input is valid.
    """
    return _parse_ip(ipaddr) is not None


def is_ipv4(ipaddr: str | ipaddress.IPv4Address | ipaddress.IPv6Address | ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    """Check whether an address or network is IPv4.

    Args:
        ipaddr: Address or network to check.

    Returns:
        True for valid IPv4 inputs.
    """
    if isinstance(ipaddr, str):
        ipaddr = _parse_ip(ipaddr)
    return isinstance(ipaddr, (ipaddress.IPv4Address, ipaddress.IPv4Network))


def is_ipv6(ipaddr: str | ipaddress.IPv4Address | ipaddress.IPv6Address | ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    """Check whether an address or network is IPv6.

    Args:
        ipaddr: Address or network to check.

    Returns:
        True for valid IPv6 inputs.
    """
    if isinstance(ipaddr, str):
        ipaddr = _parse_ip(ipaddr)
    return isinstance(ipaddr, (ipaddress.IPv6Address, ipaddress.IPv6Network))


def is_private(cidr: str | ipaddress.IPv4Address | ipaddress.IPv6Address):
    """
    Check if the IP address is private.

    Args:
        cidr: The IP address to check.

    Returns:
        bool: True if the IP address is private, False otherwise.
    """
    return ipaddress.ip_address(cidr).is_private

def to_int(ipaddr: str | ipaddress.IPv4Address | ipaddress.IPv6Address):
    return int(ipaddress.ip_address(ipaddr))

def to_str(ipaddr: int | ipaddress.IPv4Address | ipaddress.IPv6Address):
    return str(ipaddress.ip_address(ipaddr))

def is_in_network(ipaddr: str | int, network: str | int):
    """
    Check if the IP address is in the given network.

    Args:
        ipaddr (str | int): The IP address to check. (e.g. "1.1.1.1"))
        network (str | int): The network to check against. (e.g. "1.1.1.0/24")

    Returns:
        bool: True if the IP address is in the network, False otherwise.
    """
    return ipaddress.ip_address(ipaddr) in ipaddress.ip_network(network)

def prefixlen(cidr: str | ipaddress.IPv4Network | ipaddress.IPv6Network):
    """
    Get the prefix length of the given IP address.

    Args:
        cidr: The IP address to get the prefix length of.

    Returns:
        int: The prefix length of the given IP address.
    """
    return ipaddress.ip_network(cidr).prefixlen

def network_to_address(cidr: str | ipaddress.IPv4Network | ipaddress.IPv6Network):
    return ipaddress.ip_network(cidr).network_address
