"""Download and stage MaxMind databases without extracting archive paths."""

import gzip
import shutil
import tarfile
import zlib
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile
from typing import BinaryIO, Iterator
from urllib.parse import urlsplit

import requests


_STORAGE_HOST = "mm-prod-geoip-databases.a2649acb697e2c09b632799562c076f2.r2.cloudflarestorage.com"
_MAX_DOWNLOAD = 256 * 1024 * 1024
_MAX_ARCHIVE = 512 * 1024 * 1024


@contextmanager
def _request(method: str, edition: str, auth: tuple[str, str]) -> Iterator[requests.Response]:
    url = f"https://download.maxmind.com/geoip/databases/{edition}/download?suffix=tar.gz"
    try:
        for attempt in range(2):
            with requests.request(method, url, auth=auth if attempt == 0 else None,
                                  stream=True, timeout=(10, 60), allow_redirects=False) as response:
                if response.status_code == 200:
                    yield response
                    return
                if not response.is_redirect or attempt:
                    raise OSError(f"MaxMind {method} failed (HTTP {response.status_code})")
                url = response.headers["Location"]
                target = urlsplit(url)
                if target.scheme != "https" or target.netloc != _STORAGE_HOST:
                    raise OSError("Unexpected MaxMind download redirect")
    except requests.RequestException:
        # Request errors can contain a presigned URL.
        raise OSError(f"MaxMind {method} failed") from None


def _modified_time(response: requests.Response) -> int:
    date = parsedate_to_datetime(response.headers.get("Last-Modified", ""))
    if date.tzinfo is None:
        raise ValueError("Missing time zone in MaxMind response")
    return int(date.timestamp())


def latest_build(edition: str, auth: tuple[str, str]) -> int:
    """Read the remote timestamp without downloading the archive.

    Args:
        edition: GeoLite2 database name.
        auth: MaxMind account ID and license key.

    Returns:
        Last modification time in Unix seconds.
    """
    with _request("HEAD", edition, auth) as response:
        return _modified_time(response)


def _unpack(archive: BinaryIO, output: BinaryIO, filename: str) -> None:
    found = False
    with tarfile.open(fileobj=archive, mode="r:") as files:
        for member in files:
            if not member.isdir() and not member.isreg():
                raise ValueError("Invalid MaxMind archive member")
            if Path(member.name).name != filename:
                continue
            if found or not member.isreg() or not 0 < member.size <= _MAX_ARCHIVE:
                raise ValueError("Invalid or duplicate GeoLite2 database")
            with files.extractfile(member) as source:
                shutil.copyfileobj(source, output)
            found = True
    if not found:
        raise ValueError("Missing GeoLite2 database in archive")


def _download(edition: str, auth: tuple[str, str], output: BinaryIO) -> int | None:
    with TemporaryFile() as compressed, TemporaryFile() as archive:
        with _request("GET", edition, auth) as response:
            modified = _modified_time(response) if "Last-Modified" in response.headers else None
            for chunk in response.iter_content(65536):
                if compressed.tell() + len(chunk) > _MAX_DOWNLOAD:
                    raise ValueError("MaxMind download too large")
                compressed.write(chunk)
        compressed.seek(0)
        with gzip.GzipFile(fileobj=compressed) as stream:
            while chunk := stream.read(65536):
                if archive.tell() + len(chunk) > _MAX_ARCHIVE:
                    raise ValueError("MaxMind archive too large")
                archive.write(chunk)
        archive.seek(0)
        _unpack(archive, output, edition + ".mmdb")
        return modified


@contextmanager
def stage_database(path: Path, edition: str, auth: tuple[str, str]) -> Iterator[tuple[Path, int | None]]:
    """Stage a candidate next to its destination for atomic replacement.

    Args:
        path: Destination database path.
        edition: GeoLite2 database name.
        auth: MaxMind account ID and license key.

    Yields:
        The temporary path and the remote modification timestamp.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            modified = _download(edition, auth, output)
            output.close()
            yield temporary, modified
        except (tarfile.TarError, EOFError, zlib.error) as exc:
            raise ValueError("Corrupt MaxMind archive") from exc
        finally:
            output.close()
            temporary.unlink(missing_ok=True)
