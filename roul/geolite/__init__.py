"""Local GeoLite2 lookups with optional authenticated MMDB updates."""

import logging
import os
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import TracebackType

from ._csv import CSVDatabase, EDITIONS as _EDITIONS
from ._download import latest_build, stage_database
from ._mmdb import MMDB


_CHECK_INTERVAL = 24 * 60 * 60


def _known_release(path: Path, epoch: int) -> int:
    # Archive publication can lag the build timestamp embedded in the MMDB.
    try:
        with path.open("rb") as source:
            build, modified = map(int, source.read(64).split())
        if build == epoch:
            return max(epoch, modified)
    except (OSError, ValueError):
        return epoch
    return epoch


def _remember_release(path: Path, epoch: int, modified: int | None) -> None:
    if modified is None or modified <= epoch:
        return
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                output.write(f"{epoch} {modified}\n".encode())
                output.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    except OSError:
        logging.getLogger(__name__).warning("Could not cache GeoLite2 release timestamp")


class Database:
    """A GeoLite2 reader managed by load()."""

    def __init__(self, reader: MMDB | CSVDatabase | None) -> None:
        self._reader = reader
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None

    @property
    def database_type(self) -> str:
        """Return the edition of the open database."""
        with self._lock:
            return self._current().database_type

    def _current(self) -> MMDB | CSVDatabase:
        if self._reader is None:
            raise ValueError("GeoLite2 database is closed")
        return self._reader

    def lookup(self, ip: str) -> dict | None:
        """Look up a single address.

        Args:
            ip: IPv4 or IPv6 address.

        Returns:
            The database record, or None if no network matches.

        Raises:
            ValueError: If the address is invalid or the database is closed.
        """
        if not isinstance(ip, str):
            raise ValueError("Invalid IP address")
        with self._lock:
            return self._current().lookup(ip)

    def _refresh(self, path: Path, edition: str, auth: tuple[str, str]) -> None:
        current = self._reader
        stamp = path.with_name(path.name + ".last-modified")
        try:
            modified = None
            if current is not None:
                modified = latest_build(edition, auth)
                if modified <= _known_release(stamp, current.build_epoch):
                    return
            if self._stop.is_set():
                return
            with stage_database(path, edition, auth) as (temporary, downloaded):
                candidate = MMDB(temporary)
                try:
                    if candidate.database_type != edition:
                        raise ValueError("Downloaded GeoLite2 edition does not match")
                    if current is not None and candidate.build_epoch < current.build_epoch:
                        raise ValueError("Downloaded GeoLite2 database is older than the local copy")
                    with self._lock:
                        if self._stop.is_set():
                            return
                        if current is None or candidate.build_epoch > current.build_epoch:
                            temporary.replace(path)
                            self._reader = candidate
                        _remember_release(stamp, candidate.build_epoch, downloaded or modified)
                finally:
                    if self._reader is not candidate:
                        candidate.close()
                    elif current is not None:
                        current.close()
        except (OSError, ValueError, OverflowError):
            if current is None:
                raise
            logging.getLogger(__name__).warning("GeoLite2 update failed, keeping the local database")

    def _check_daily(self, path: Path, edition: str, auth: tuple[str, str]) -> None:
        while not self._stop.wait(_CHECK_INTERVAL):
            self._refresh(path, edition, auth)

    def close(self) -> None:
        """Stop automatic checks and release the database.

        Returns:
            None. Repeated calls are safe.
        """
        self._stop.set()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join()
        with self._lock:
            if self._reader is not None:
                self._reader.close()
                self._reader = None

    def __enter__(self) -> "Database":
        self._current()
        return self

    def __exit__(self, exc_type: type | None, exc: BaseException | None, traceback: TracebackType | None) -> None:
        self.close()


def load(path: str | os.PathLike[str] | None = None, *, account_id: str | int | None = None, license_key: str | None = None, edition: str | None = None, locale: str = "en") -> Database:
    """Open a local MMDB or extracted GeoLite2 CSV directory.

    Args:
        path: File or directory. Credentials alone use ~/.cache/roul.
        account_id: MaxMind account ID for automatic MMDB downloads.
        license_key: MaxMind license key paired with the account ID.
        edition: GeoLite2-City, GeoLite2-Country or GeoLite2-ASN.
        locale: CSV locations language code.

    Returns:
        A closable reader. With credentials, it checks on open and daily.
    """
    if edition is not None and edition not in _EDITIONS:
        raise ValueError("Unsupported GeoLite2 edition")
    auth = None
    if account_id is not None or license_key is not None:
        if not str(account_id).isascii() or not str(account_id).isdecimal() or not isinstance(license_key, str) or not license_key.strip():
            raise ValueError("Provide both a numeric MaxMind account ID and a license key")
        auth = (str(account_id), license_key)

    if path is None:
        if auth is None:
            raise ValueError("Provide a local path or MaxMind credentials")
        edition = edition or "GeoLite2-City"
        path = Path.home() / ".cache" / "roul" / (edition + ".mmdb")
    path = Path(path).expanduser().absolute()
    if path.is_dir():
        if auth:
            raise ValueError("Automatic updates require an MMDB path")
        return Database(CSVDatabase(path, edition, locale))

    reader = MMDB(path) if path.exists() or not auth else None
    if reader is not None and edition and reader.database_type != edition:
        reader.close()
        raise ValueError("Local GeoLite2 edition does not match")
    database = Database(reader)
    if auth:
        try:
            if reader is None and path.suffix.lower() != ".mmdb":
                raise ValueError("Expected a .mmdb download destination")
            edition = edition or (reader.database_type if reader else path.stem)
            if edition not in _EDITIONS:
                raise ValueError("Specify the GeoLite2 edition for automatic updates")
            database._refresh(path, edition, auth)
            database._worker = threading.Thread(target=database._check_daily, args=(path, edition, auth), daemon=True)
            database._worker.start()
        except BaseException:
            database.close()
            raise
    return database
