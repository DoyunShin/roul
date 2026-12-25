from collections.abc import Iterator
import io
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from requests import HTTPError, Response, Timeout

import roul.asn


_NAMES = 'asn,name\nAS42,"Example, 서울"\n'.encode()
_ROUTES = b'{"CIDR":"0.0.0.0/0","ASN":42}\n{"CIDR":"::/0","ASN":42}\n'


def _response(body: bytes, status: int = 200) -> Response:
    response = Response()
    response.status_code = status
    response.raw = io.BytesIO(body)
    return response


class UpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        config = patch.multiple(roul.asn, UA="offline test", _STATE=roul.asn._STATE)
        config.start()
        self.addCleanup(config.stop)
        request = patch("roul.asn.bgptools.get")
        self.get = request.start()
        self.addCleanup(request.stop)
        self.get.side_effect = [_response(_NAMES), _response(_ROUTES)]
        roul.asn.update()

    def test_decoding_and_timeout(self) -> None:
        self.assertEqual(roul.asn.search_asn_name(42), "Example, 서울")
        for call in self.get.call_args_list:
            connect, read = call.kwargs["timeout"]
            self.assertTrue(0 < connect < float("inf"))
            self.assertTrue(0 < read < float("inf"))
        with self.assertRaises(ValueError):
            roul.asn.search_asn_name(100)

    def test_refresh_replaces_legacy_assignments(self) -> None:
        for name in roul.asn._STATE._fields:
            self.addCleanup(vars(roul.asn).pop, name, None)
        roul.asn.ASNS = {7: "custom"}
        roul.asn.TABLE_IPV4 = None
        roul.asn.TABLE_IPV6 = None
        roul.asn.UPDATED_AT = 0
        self.get.side_effect = [_response(_NAMES), _response(_ROUTES)]
        roul.asn.update()
        self.assertEqual(roul.asn.search_asn_name(42), "Example, 서울")
        self.assertEqual(roul.asn.search_asn_as_ip("::1"), 42)
        self.assertEqual(roul.asn.search_asn_as_ip("1.1.1.1"), 42)
        self.assertGreater(roul.asn.UPDATED_AT, 0)

    def test_failed_updates_keep_snapshot(self) -> None:
        before = roul.asn._STATE
        for error, responses in [
            (HTTPError, [_response(_NAMES, 503)]),
            (HTTPError, [_response(_NAMES), _response(_ROUTES, 503)]),
            (Timeout, [_response(_NAMES), Timeout()]),
            (UnicodeDecodeError, [_response(_NAMES + b"AS7,\xff")]),
            (ValueError, [_response(b"")]),
            (ValueError, [_response(b"asn,name\n")]),
            (ValueError, [_response(_NAMES + b"bad\nAS7,Other\n")]),
            (ValueError, [_response(_NAMES), _response(b"")]),
            (ValueError, [_response(_NAMES), _response(_ROUTES.splitlines()[0])]),
            (ValueError, [_response(_NAMES), _response(_ROUTES + b"bad\n" + _ROUTES)]),
            (ValueError, [_response(_NAMES), _response(_ROUTES.replace(b":42", b":null"))]),
        ]:
            with self.subTest(error=error, responses=responses):
                self.get.side_effect = responses
                with self.assertRaises(error):
                    roul.asn.update()
                self.assertIs(roul.asn._STATE, before)

    def test_readers_see_previous_snapshot_until_update_finishes(self) -> None:
        started = threading.Event()
        resume = threading.Event()

        def delayed_responses() -> Iterator[Response]:
            yield _response(_NAMES.replace(b"42", b"43"))
            started.set()
            if not resume.wait(5):
                raise TimeoutError("Update did not resume")
            yield _response(_ROUTES.replace(b"42", b"43"))

        self.get.side_effect = delayed_responses()
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(roul.asn.update)
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(roul.asn.search_asn_as_ip("::1"), 42)
                self.assertEqual(roul.asn.search_asn_name(42), "Example, 서울")
            finally:
                resume.set()
            future.result(timeout=5)
        self.assertEqual(roul.asn.search_asn_as_ip("::1"), 43)
        self.assertEqual(roul.asn.search_asn_as_ip("1.1.1.1"), 43)
        self.assertEqual(roul.asn.search_asn_name(43), "Example, 서울")
