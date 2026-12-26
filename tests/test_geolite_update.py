import io
import tarfile
import tempfile
import threading
import time
import unittest
from collections.abc import Iterator
from email.utils import formatdate
from pathlib import Path
from unittest.mock import patch

from requests import Response

import roul.geolite
from tests.test_geolite_mmdb import make_mmdb


_R2_HOST = "mm-prod-geoip-databases.a2649acb697e2c09b632799562c076f2.r2.cloudflarestorage.com"


def _response(status: int = 200, body: bytes = b"", **headers: str) -> Response:
    response = Response()
    response.status_code = status
    response.url = "https://download.maxmind.com/database"
    response.headers.update(headers)
    response.raw = io.BytesIO(body)
    response._content = body
    response._content_consumed = True
    return response


def _archive(database: bytes, edition: str = "GeoLite2-Country", duplicate: bool = False) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for index in range(2 if duplicate else 1):
            info = tarfile.TarInfo(f"{edition}_20240101/{edition}.mmdb")
            info.size = len(database)
            info.mtime = index
            archive.addfile(info, io.BytesIO(database))
    return output.getvalue()


class GeoLiteUpdateTests(unittest.TestCase):
    def test_local_reader_is_offline_and_close_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch("requests.request") as request:
            path = Path(directory) / "local.mmdb"
            path.write_bytes(make_mmdb())
            with roul.geolite.load(str(path)) as reader:
                self.assertIsInstance(reader.lookup("1.1.1.1"), dict)
                self.assertIsNone(reader.lookup("1.1.1.2"))
            reader.close()
            with self.assertRaises(ValueError):
                reader.lookup("1.1.1.1")
            request.assert_not_called()

    def test_credentials_must_be_provided_together(self) -> None:
        for account_id, license_key in (("account", None), (None, "secret")):
            with self.subTest(account_id=account_id, license_key=license_key):
                with self.assertRaises(ValueError):
                    roul.geolite.load(account_id=account_id, license_key=license_key)

    def test_credentials_download_and_reuse_each_edition(self) -> None:
        records = {
            "GeoLite2-City": {"city": {"names": {"en": "Example"}}},
            "GeoLite2-Country": {"registered_country": {"iso_code": "AU"}},
            "GeoLite2-ASN": {"autonomous_system_number": 13335, "autonomous_system_organization": "Cloudflare, Inc."},
        }
        with tempfile.TemporaryDirectory() as directory, patch.object(Path, "home", return_value=Path(directory)):
            for edition, record in records.items():
                database = make_mmdb(edition, record=record)
                modified = {"Last-Modified": formatdate(1_700_001_000, usegmt=True)}
                responses = [_response(body=_archive(database, edition), **modified), _response(**modified)]
                options = {} if edition == "GeoLite2-City" else {"edition": edition}
                with self.subTest(edition=edition), patch("requests.request", side_effect=responses) as request:
                    for _ in range(2):
                        with roul.geolite.load(account_id="123", license_key="token", **options) as reader:
                            self.assertEqual(reader.database_type, edition)
                            self.assertEqual(reader.lookup("1.1.1.1"), record)
                    path = Path(directory) / ".cache" / "roul" / f"{edition}.mmdb"
                    self.assertEqual(path.read_bytes(), database)
                    url = f"https://download.maxmind.com/geoip/databases/{edition}/download?suffix=tar.gz"
                    self.assertEqual([call.args for call in request.call_args_list], [("GET", url), ("HEAD", url)])
                    self.assertEqual(request.call_args.kwargs["auth"], ("123", "token"))

    def test_daily_refresh_switches_asn_records_after_download(self) -> None:
        edition = "GeoLite2-ASN"
        old = make_mmdb(edition, record={"autonomous_system_number": 64512})
        new = make_mmdb(edition, 1_800_000_000, record={"autonomous_system_number": 64513})
        downloading = threading.Event()
        resume = threading.Event()
        next_check = threading.Event()

        def responses() -> Iterator[Response]:
            yield _response(**{"Last-Modified": formatdate(1_700_000_000, usegmt=True)})
            yield _response(**{"Last-Modified": formatdate(1_800_000_000, usegmt=True)})
            downloading.set()
            if not resume.wait(3):
                raise TimeoutError("Download blocked")
            yield _response(body=_archive(new, edition))
            next_check.set()
            while True:
                yield _response(**{"Last-Modified": formatdate(1_800_000_000, usegmt=True)})

        with tempfile.TemporaryDirectory() as directory, patch("requests.request", side_effect=responses()):
            path = Path(directory) / f"{edition}.mmdb"
            path.write_bytes(old)
            with patch.object(roul.geolite, "_CHECK_INTERVAL", 0.01), roul.geolite.load(path, account_id="123", license_key="token") as reader:
                try:
                    self.assertTrue(downloading.wait(2))
                    self.assertEqual(reader.lookup("1.1.1.1")["autonomous_system_number"], 64512)
                finally:
                    resume.set()
                self.assertTrue(next_check.wait(2))
                self.assertEqual(reader.lookup("1.1.1.1")["autonomous_system_number"], 64513)
                self.assertEqual(path.read_bytes(), new)

    def test_new_release_replaces_existing_database(self) -> None:
        old = make_mmdb(build_epoch=1_700_000_000)
        new = make_mmdb(build_epoch=1_800_000_000)
        modified = formatdate(1_800_000_000, usegmt=True)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "GeoLite2-Country.mmdb"
            path.write_bytes(old)
            responses = [_response(**{"Last-Modified": modified}), _response(body=_archive(new))]
            with patch("requests.request", side_effect=responses):
                reader = roul.geolite.load(path, account_id="123", license_key="token")
            try:
                self.assertEqual(path.read_bytes(), new)
                self.assertIsInstance(reader.lookup("1.1.1.1"), dict)
            finally:
                reader.close()

    def test_publication_later_than_build_is_downloaded_only_once(self) -> None:
        modified = {"Last-Modified": formatdate(1_700_000_100, usegmt=True)}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "GeoLite2-Country.mmdb"
            path.write_bytes(make_mmdb())
            responses = [_response(**modified), _response(body=_archive(make_mmdb())), _response(**modified)]
            with patch("requests.request", side_effect=responses) as request:
                for _ in range(2):
                    with roul.geolite.load(path, account_id="123", license_key="token") as reader:
                        self.assertIsInstance(reader.lookup("1.1.1.1"), dict)
            self.assertEqual([call.args[0] for call in request.call_args_list], ["HEAD", "GET", "HEAD"])

    def test_redirect_does_not_forward_credentials(self) -> None:
        database = make_mmdb()
        redirect = _response(302, Location=f"https://{_R2_HOST}/database.tar.gz")
        with tempfile.TemporaryDirectory() as directory, patch("requests.request", side_effect=[redirect, _response(body=_archive(database))]) as request:
            reader = roul.geolite.load(Path(directory) / "GeoLite2-Country.mmdb", account_id="123", license_key="token")
            reader.close()
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[0].kwargs["auth"], ("123", "token"))
        self.assertIsNone(request.call_args_list[1].kwargs.get("auth"))
        self.assertIn(_R2_HOST, request.call_args_list[1].args[1])

    def test_untrusted_redirect_is_rejected(self) -> None:
        redirect = _response(302, Location="https://example.org/archive?key=private-token")
        with tempfile.TemporaryDirectory() as directory, patch("requests.request", return_value=redirect) as request:
            path = Path(directory) / "GeoLite2-Country.mmdb"
            with self.assertRaises(OSError) as caught:
                roul.geolite.load(path, account_id="123", license_key="private-token")
            self.assertNotIn("private-token", str(caught.exception))
            self.assertEqual(request.call_count, 1)
            self.assertEqual(list(path.parent.iterdir()), [])

    def test_bad_update_keeps_current_database(self) -> None:
        database = make_mmdb()
        modified = formatdate(1_800_000_000, usegmt=True)
        head = _response()
        head.headers["Last-Modified"] = modified
        for body in (_archive(database, duplicate=True), _archive(b"invalid"), _archive(make_mmdb("GeoLite2-ASN")), _archive(make_mmdb(build_epoch=1))):
            with self.subTest(body=len(body)), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "GeoLite2-Country.mmdb"
                path.write_bytes(database)
                with patch("requests.request", side_effect=[head, _response(body=body)]), self.assertLogs("roul.geolite", "WARNING"):
                    reader = roul.geolite.load(path, account_id="123", license_key="token")
                try:
                    self.assertEqual(path.read_bytes(), database)
                    self.assertIsInstance(reader.lookup("1.1.1.1"), dict)
                finally:
                    reader.close()

    def test_missing_database_rejects_invalid_download_without_secret_leak(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch("requests.request", return_value=_response(body=_archive(b"invalid"))):
            with self.assertRaises((OSError, ValueError)) as raised:
                roul.geolite.load(Path(directory) / "GeoLite2-Country.mmdb", account_id="123", license_key="private-token")
        self.assertNotIn("123", str(raised.exception))
        self.assertNotIn("private-token", str(raised.exception))

    def test_head_error_keeps_current_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "GeoLite2-Country.mmdb"
            database = make_mmdb()
            path.write_bytes(database)
            with patch("requests.request", return_value=_response(503)), self.assertLogs("roul.geolite", "WARNING"):
                reader = roul.geolite.load(path, account_id="123", license_key="private-token")
            reader.close()
            self.assertEqual(path.read_bytes(), database)

    def test_http_error_does_not_expose_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch("requests.request", return_value=_response(401)):
            with self.assertRaises(OSError) as raised:
                roul.geolite.load(Path(directory) / "GeoLite2-Country.mmdb", account_id="123", license_key="private-token")
        self.assertNotIn("private-token", str(raised.exception))

    def test_close_during_refresh_preserves_previous_file(self) -> None:
        started = threading.Event()
        resume = threading.Event()
        original = make_mmdb()
        replacement = make_mmdb(build_epoch=1_800_000_000)

        def responses() -> Iterator[Response]:
            yield _response(**{"Last-Modified": formatdate(1_700_000_000, usegmt=True)})
            yield _response(**{"Last-Modified": formatdate(1_800_000_000, usegmt=True)})
            started.set()
            if not resume.wait(3):
                raise TimeoutError("Download blocked")
            yield _response(body=_archive(replacement))

        with tempfile.TemporaryDirectory() as directory, patch("requests.request", side_effect=responses()):
            path = Path(directory) / "GeoLite2-Country.mmdb"
            path.write_bytes(original)
            with patch.object(roul.geolite, "_CHECK_INTERVAL", 0.01):
                reader = roul.geolite.load(path, account_id="123", license_key="token")
                try:
                    self.assertTrue(started.wait(2))
                    self.assertIsInstance(reader.lookup("1.1.1.1"), dict)
                    closing = threading.Thread(target=reader.close)
                    closing.start()
                    self.assertTrue(reader._stop.wait(2))
                finally:
                    resume.set()
                    reader.close()
                closing.join(2)
                self.assertFalse(closing.is_alive())
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_background_check_stops_on_close(self) -> None:
        checked = threading.Event()
        calls = 0

        def request(*args: object, **kwargs: object) -> Response:
            nonlocal calls
            calls += 1
            if calls >= 2:
                checked.set()
            response = _response()
            response.headers["Last-Modified"] = formatdate(1_600_000_000, usegmt=True)
            return response

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "GeoLite2-Country.mmdb"
            path.write_bytes(make_mmdb())
            with patch.object(roul.geolite, "_CHECK_INTERVAL", 0.01), patch("requests.request", side_effect=request):
                reader = roul.geolite.load(path, account_id="123", license_key="token")
                self.assertTrue(checked.wait(1))
                reader.close()
                count = calls
                time.sleep(0.03)
        self.assertEqual(calls, count)


if __name__ == "__main__":
    unittest.main()
