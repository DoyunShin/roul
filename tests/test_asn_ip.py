import ipaddress
import unittest
from unittest.mock import patch

import roul.asn
import roul.ip
from roul.asn.bgptools import _process_table_data
from roul.ip.prefix import PrefixTable


class RouteTests(unittest.TestCase):
    def test_prefix_table_validates_width(self) -> None:
        for width in (-1, 0, 31, 32.0, 33, 64, 127, 129):
            with self.subTest(width=width):
                with self.assertRaisesRegex(ValueError, "32 or 128"):
                    PrefixTable(width)

    def test_invalid_prefix_does_not_modify_table(self) -> None:
        table = PrefixTable(32)
        table.add("192.0.2.0/24", 42)
        prefixes = {shift: bucket.copy() for shift, bucket in table._prefixes.items()}
        ordered = list(table._ordered)

        for cidr in (
            "192.0.2.1/-1",
            "192.0.2.1/33",
            "192.0.2.1/2_4",
            "127.1/32",
            "2001:db8::/32",
            "invalid/24",
        ):
            with self.subTest(cidr=cidr):
                with self.assertRaises(ValueError):
                    table.add(cidr, 1)
                self.assertEqual(table._prefixes, prefixes)
                self.assertEqual(table._ordered, ordered)

    def test_prefix_table_rejects_address_family_mismatch(self) -> None:
        v4 = PrefixTable(32)
        v6 = PrefixTable(128)
        v4.add("192.0.2.0/24", 4)
        v6.add("2001:db8::/32", 6)

        for table, address in (
            (v4, "2001:db8::1"),
            (v4, ipaddress.IPv6Address("2001:db8::1")),
            (v6, "192.0.2.1"),
            (v6, ipaddress.IPv4Address("192.0.2.1")),
        ):
            with self.subTest(table=table.bit_length, address=address):
                with self.assertRaisesRegex(ValueError, "address must be IPv"):
                    table.search_best(address)

    def test_legacy_radix_import(self) -> None:
        self.assertIs(roul.ip.radix.RadixTree, PrefixTable)
        from roul.ip.radix import RadixTree

        self.assertIsInstance(roul.asn.TABLE_IPV4, RadixTree)
        self.assertIsInstance(roul.asn.TABLE_IPV6, RadixTree)
        table = RadixTree(bit_length=32)
        table.add("192.0.2.0/24", 42)
        self.assertEqual(table.search_best("192.0.2.1"), 42)

    def test_longest_prefix_and_replacement(self) -> None:
        for width, network, host, neighbor, outside in (
            (32, "192.0.2.9/24", "192.0.2.1", "192.0.2.255", "192.0.3.0"),
            (128, "2001:db8::9/64", "2001:db8::1", "2001:db8::ffff", "2001:db8:0:1::"),
        ):
            with self.subTest(width=width):
                table = PrefixTable(width)
                table.add(host, 1)
                table.add(network, 2)
                table.add(f"{neighbor}/{network.split('/')[1]}", 3)
                with self.assertRaisesRegex(ValueError, "No match found"):
                    table.search_best(outside)
                table.add(f"{outside}/0", 0)
                self.assertEqual(table.search_best(outside), 0)
                self.assertEqual(table.search_best(neighbor), 3)
                self.assertEqual(table.search_best(host), 1)
                table.add(f"{host}/{width}", 4)
                self.assertEqual(table.search_best(host), 4)

    def test_table_lookup(self) -> None:
        v4, v6 = PrefixTable(32), PrefixTable(128)
        _process_table_data([
            '{"CIDR":"0.0.0.0/0","ASN":1,"Hits":74}\n',
            '{"ASN": 2, "CIDR": "::/0"}',
        ], v4, v6)
        with patch.multiple(roul.asn, TABLE_IPV4=v4, TABLE_IPV6=v6):
            self.assertEqual(roul.asn.search_asn_as_ip("0.0.0.1"), 1)
            self.assertEqual(roul.asn.search_asn_as_ip("::1"), 2)
            for invalid in ("invalid", "192.0.2.0/24", "::/0"):
                with self.assertRaises(ValueError):
                    roul.asn.search_asn_as_ip(invalid)
            with self.assertRaises(TypeError):
                roul.asn.search_asn_as_ip(1)

    def test_ip_families(self) -> None:
        for value in ("192.0.2.0/24", "192.0.2.1", "2001:db8::/32", "::1"):
            self.assertTrue(roul.ip.is_valid(value))
            parsed = ipaddress.ip_network(value) if "/" in value else ipaddress.ip_address(value)
            for addr in (value, parsed):
                self.assertEqual(roul.ip.is_ipv4(addr), parsed.version == 4)
                self.assertEqual(roul.ip.is_ipv6(addr), parsed.version == 6)
        for invalid in ("192.0.2.1/24", "::1/64", "invalid"):
            self.assertFalse(roul.ip.is_valid(invalid))
            self.assertFalse(roul.ip.is_ipv4(invalid))
            self.assertFalse(roul.ip.is_ipv6(invalid))
