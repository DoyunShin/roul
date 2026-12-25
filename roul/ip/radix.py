"""Compatibility import for the original routing table API."""

from .prefix import PrefixTable as RadixTree

__all__ = ["RadixTree"]
