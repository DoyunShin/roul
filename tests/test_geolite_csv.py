import csv
import tempfile
import unittest
from pathlib import Path

from roul.geolite import load


_LOCATION_HEADER = ["geoname_id", "locale_code", "continent_code", "continent_name", "country_iso_code", "country_name", "subdivision_1_iso_code", "subdivision_1_name", "subdivision_2_iso_code", "subdivision_2_name", "city_name", "metro_code", "time_zone", "is_in_european_union"]
_CITY_HEADER = ["network", "geoname_id", "registered_country_geoname_id", "represented_country_geoname_id", "is_anonymous_proxy", "is_satellite_provider", "postal_code", "latitude", "longitude", "accuracy_radius"]
_COUNTRY_HEADER = ["network", "geoname_id", "registered_country_geoname_id", "represented_country_geoname_id", "is_anonymous_proxy", "is_satellite_provider"]
_ASN_HEADER = ["network", "autonomous_system_number", "autonomous_system_organization"]


def _write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(header)
        writer.writerows(rows)


def _make_location(identifier: str, country: str, name: str) -> list[str]:
    return [identifier, "en", "NA", "North America", country, name, "", "", "", "", "", "", "America/New_York", "0"]


class CSVDatabaseTests(unittest.TestCase):
    def test_city_lookup_links_locations_and_converts_types(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            _write_csv(directory / "GeoLite2-City-Locations-en.csv", _LOCATION_HEADER, [_make_location("1", "US", "United States"), _make_location("2", "CA", "Canada")])
            _write_csv(directory / "GeoLite2-City-Blocks-IPv4.csv", _CITY_HEADER, [["1.1.1.0/24", "1", "1", "2", "0", "0", "10001", "40.5", "-73.5", "20"]])
            _write_csv(directory / "GeoLite2-City-Blocks-IPv6.csv", _CITY_HEADER, [["2001:db8::/32", "2", "2", "", "0", "1", "", "45.0", "-75.0", "50"]])

            database = load(directory)
            result = database.lookup("1.1.1.1")
            self.assertEqual(database.database_type, "GeoLite2-City")
            self.assertEqual(result["network"], "1.1.1.0/24")
            self.assertEqual(result["latitude"], 40.5)
            self.assertEqual(result["accuracy_radius"], 20)
            self.assertFalse(result["is_anonymous_proxy"])
            self.assertEqual(result["location"]["country_iso_code"], "US")
            self.assertEqual(result["represented_country"]["country_iso_code"], "CA")
            self.assertIsNone(database.lookup("192.0.2.1"))
            database.close()
            database.close()
            with self.assertRaisesRegex(ValueError, "closed"):
                database.lookup("1.1.1.1")

    def test_country_and_asn_editions(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            _write_csv(directory / "GeoLite2-Country-Locations-en.csv", _LOCATION_HEADER, [_make_location("1", "US", "United States")])
            _write_csv(directory / "GeoLite2-Country-Blocks-IPv4.csv", _COUNTRY_HEADER, [["8.8.8.0/24", "1", "1", "", "0", "0"]])
            _write_csv(directory / "GeoLite2-Country-Blocks-IPv6.csv", _COUNTRY_HEADER, [["2001:4860::/32", "1", "1", "", "0", "0"]])
            country = load(directory)
            self.assertEqual(country.lookup("8.8.8.8")["registered_country"]["country_name"], "United States")

        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            _write_csv(directory / "GeoLite2-ASN-Blocks-IPv4.csv", _ASN_HEADER, [["8.8.8.0/24", "15169", "Google LLC"]])
            _write_csv(directory / "GeoLite2-ASN-Blocks-IPv6.csv", _ASN_HEADER, [["2001:4860::/32", "15169", "Google LLC"]])
            asn = load(directory)
            self.assertEqual(asn.lookup("8.8.8.8"), {"network": "8.8.8.0/24", "autonomous_system_number": 15169, "autonomous_system_organization": "Google LLC"})

    def test_rejects_ambiguous_or_invalid_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            for edition in ("GeoLite2-City", "GeoLite2-Country"):
                (directory / f"{edition}-Blocks-IPv4.csv").touch()
            with self.assertRaisesRegex(ValueError, "exactly one"):
                load(directory)

        cases = ("duplicate network", "missing reference", "wrong family", "host bits", "duplicate location")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory_name:
                directory = Path(directory_name)
                locations = [_make_location("1", "US", "United States")]
                if case == "duplicate location":
                    locations.append(_make_location("1", "US", "Duplicate"))
                _write_csv(directory / "GeoLite2-Country-Locations-en.csv", _LOCATION_HEADER, locations)
                v4_rows = [["8.8.8.0/24", "1", "1", "", "0", "0"]]
                v6_rows = [["2001:4860::/32", "1", "1", "", "0", "0"]]
                if case == "duplicate network":
                    v4_rows.append(v4_rows[0])
                elif case == "missing reference":
                    v4_rows[0][1] = "99"
                elif case == "host bits":
                    v4_rows[0][0] = "8.8.8.1/24"
                elif case == "wrong family":
                    v4_rows[0][0] = "2001:db8::/32"
                _write_csv(directory / "GeoLite2-Country-Blocks-IPv4.csv", _COUNTRY_HEADER, v4_rows)
                _write_csv(directory / "GeoLite2-Country-Blocks-IPv6.csv", _COUNTRY_HEADER, v6_rows)
                with self.assertRaises(ValueError):
                    load(directory)

    def test_rejects_missing_columns_and_invalid_typed_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            _write_csv(directory / "GeoLite2-ASN-Blocks-IPv4.csv", ["network"], [["8.8.8.0/24"]])
            _write_csv(directory / "GeoLite2-ASN-Blocks-IPv6.csv", _ASN_HEADER, [["2001:4860::/32", "15169", "Google LLC"]])
            with self.assertRaisesRegex(ValueError, "missing"):
                load(directory)

        with tempfile.TemporaryDirectory() as directory_name:
            directory = Path(directory_name)
            _write_csv(directory / "GeoLite2-ASN-Blocks-IPv4.csv", _ASN_HEADER, [["8.8.8.0/24", "invalid", "Google LLC"]])
            _write_csv(directory / "GeoLite2-ASN-Blocks-IPv6.csv", _ASN_HEADER, [["2001:4860::/32", "15169", "Google LLC"]])
            with self.assertRaisesRegex(ValueError, "autonomous_system_number"):
                load(directory)


if __name__ == "__main__":
    unittest.main()
