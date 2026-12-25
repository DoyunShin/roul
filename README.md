# roul

`roul` is a comprehensive collection of various utility tools for Python, including high-performance ASN lookups, IP management, and more.

## Usage

### ASN Lookup

```python
import roul.asn

# Set User-Agent as required by data providers
roul.asn.UA = "YourProject contact@example.com"

# Sync data
roul.asn.update()

# Search
asn = roul.asn.search_asn_as_ip("1.1.1.1")
name = roul.asn.search_asn_name(asn)
print(f"ASN: {asn}, Name: {name}")
```

### GeoLite2 lookup

Open a local City, Country or ASN database. Local lookups work offline.

```python
from roul.geolite import load

with load("GeoLite2-City.mmdb") as db:
    record = db.lookup("8.8.8.8")
    if record:
        print(record.get("country", {}).get("iso_code"))

with load("GeoLite2-Country-CSV_20260101", locale="en") as db:
    record = db.lookup("2001:4860:4860::8888")
    if record:
        print(record.get("location", {}).get("country_iso_code"))
```

Pass the extracted CSV directory containing both IPv4 and IPv6 Blocks files.
City and Country also require a Locations file for the selected locale.
If several editions share a directory, pass `edition="GeoLite2-Country"`.
MMDB returns the original nested record. CSV returns the block columns and
any linked `location`, `registered_country` and `represented_country` rows.
Both formats return `None` for missing addresses and raise `ValueError` for
invalid addresses. Reuse the open reader across lookups.

### Automatic MMDB updates

Supply your MaxMind account ID and license key to bootstrap a database
without an existing file. Keep credentials outside your source code.

```python
import os
from roul.geolite import load

with load(
    account_id=os.environ["MAXMIND_ACCOUNT_ID"],
    license_key=os.environ["MAXMIND_LICENSE_KEY"],
) as db:
    print(db.lookup("1.1.1.1"))
```

The default cache is `~/.cache/roul/GeoLite2-City.mmdb`. To select another
edition, pass `edition="GeoLite2-Country"` or `edition="GeoLite2-ASN"`.
You can also supply a local MMDB path alongside the credentials.

Each edition has its own cache file and update schedule. Open Country and ASN
together when you need both the geographic and network records.

```python
import os
from roul.geolite import load

credentials = {
    "account_id": os.environ["MAXMIND_ACCOUNT_ID"],
    "license_key": os.environ["MAXMIND_LICENSE_KEY"],
}
with (
    load(edition="GeoLite2-Country", **credentials) as country,
    load(edition="GeoLite2-ASN", **credentials) as asn,
):
    address = "1.1.1.1"
    geo = country.lookup(address) or {}
    network = asn.lookup(address) or {}
    print(geo.get("country", {}).get("iso_code"))
    print(geo.get("registered_country", {}).get("iso_code"))
    print(network.get("autonomous_system_number"))
    print(network.get("autonomous_system_organization"))
```

Some records provide only the registered country of the network. The reader
keeps it separate from the estimated location of the IP address.

The reader checks for updates on open and every 24 hours while open.
When the archive is published after its build time, the reader records the
release timestamp in a sibling `.mmdb.last-modified` file to avoid repeat downloads.
It downloads missing files immediately and keeps the existing database
if a refresh fails. The first download must succeed when no local file exists.
Use a context manager or call `close()` to stop checks and release resources.
CSV files are managed locally. See the [MaxMind update guide](https://dev.maxmind.com/geoip/updating-databases/).

## License

Apache License 2.0
