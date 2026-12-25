from typing import NamedTuple

from roul.ip.prefix import PrefixTable


class _Snapshot(NamedTuple):
    ASNS: dict[int, str]
    TABLE_IPV4: PrefixTable
    TABLE_IPV6: PrefixTable
    UPDATED_AT: float


_STATE = _Snapshot({}, PrefixTable(32), PrefixTable(128), 0.0)
UA = "ORGID orgdomain.net - orgmail@orgdomain.net"


def _publish_snapshot(snapshot: _Snapshot) -> None:
    global _STATE
    _STATE = snapshot
    # A successful refresh supersedes direct assignments to legacy attributes.
    for name in _Snapshot._fields:
        globals().pop(name, None)


def __getattr__(name: str) -> object:
    """Expose the original module attributes from the current snapshot."""
    if name in _Snapshot._fields:
        return getattr(_STATE, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


from .bgptools import update, search_asn_name, search_asn_as_ip

__all__ = ["update", "search_asn_name", "search_asn_as_ip", "UA", *_Snapshot._fields]
