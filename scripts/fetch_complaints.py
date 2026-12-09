"""Download NYPD complaints that happened in the subway (2017 onward).

Saves raw, untouched CSV pages to data/raw/complaints/<year>/.
We never edit raw files; all cleaning happens later in DuckDB.

The download is split by year and into small pages so each request is
cheap for the server. It retries on timeouts and skips pages that were
already saved, so you can stop it and rerun it safely.

Each year folder also stores the exact query that produced it
(_query.txt), together with when NYPD last updated the dataset. If either
changes, that year's old pages are thrown away and downloaded again, so
stale data can never be mixed in, and new data is picked up when NYPD
publishes it (the current-year dataset grows every quarter; the historic
one is republished about once a year, sometimes with corrections). Weekly
runs where nothing was published download nothing.
"""

import os
import shutil
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

import json

import certifi

# Use certifi's up-to-date list of trusted certificate authorities,
# so HTTPS works the same on any Mac, Linux box, or GitHub Actions runner.
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())

# NYPD publishes past years and the current year as two datasets
# with the same columns.
HISTORIC = "https://data.cityofnewyork.us/resource/qgea-i56i.csv"
CURRENT_YTD = "https://data.cityofnewyork.us/resource/5uac-w243.csv"

FIRST_YEAR = 2017  # hourly ridership only exists from 2017
PAGE_SIZE = 20_000
TIMEOUT_SECONDS = 300
MAX_RETRIES = 4
OUT_DIR = Path("data/raw/complaints")

# Optional free token from NYC Open Data; raises the rate limit.
APP_TOKEN = os.environ.get("SOCRATA_APP_TOKEN")


def dataset_for_year(year: int) -> str:
    return CURRENT_YTD if year == date.today().year else HISTORIC


def where_for_year(year: int) -> str:
    return (
        f"cmplnt_fr_dt >= '{year}-01-01T00:00:00' "
        f"AND cmplnt_fr_dt < '{year + 1}-01-01T00:00:00' "
        # NYPD stores missing station names as the literal text '(null)',
        # so "IS NOT NULL" alone matches almost every complaint in the city.
        "AND ("
        "  (station_name IS NOT NULL AND station_name != '(null)')"
        "  OR prem_typ_desc = 'TRANSIT - NYC SUBWAY'"
        ")"
    )


_versions: dict[str, str] = {}


def dataset_version(dataset: str) -> str:
    """When the publisher last changed the rows (Socrata metadata). If the
    metadata cannot be read, return today's date: that forces a fresh
    download, which is slower but never stale."""
    if dataset not in _versions:
        dataset_id = dataset.rsplit("/", 1)[-1].removesuffix(".csv")
        url = f"https://data.cityofnewyork.us/api/views/{dataset_id}.json"
        request = urllib.request.Request(url)
        if APP_TOKEN:
            request.add_header("X-App-Token", APP_TOKEN)
        try:
            with urllib.request.urlopen(request, timeout=60, context=SSL_CONTEXT) as resp:
                updated = json.loads(resp.read()).get("rowsUpdatedAt")
            _versions[dataset] = f"rows updated {updated}" if updated else f"unknown, checked {date.today()}"
        except (TimeoutError, urllib.error.URLError, ValueError) as err:
            print(f"  could not read metadata for {dataset_id} ({err}); downloading fresh")
            _versions[dataset] = f"unknown, checked {date.today()}"
    return _versions[dataset]


def fetch_page(dataset: str, where: str, offset: int) -> bytes:
    params = {
        "$where": where,
        "$order": ":id",  # Socrata's internal row id: the cheapest stable order for paging
        "$limit": PAGE_SIZE,
        "$offset": offset,
    }
    url = f"{dataset}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url)
    if APP_TOKEN:
        request.add_header("X-App-Token", APP_TOKEN)

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(
                request, timeout=TIMEOUT_SECONDS, context=SSL_CONTEXT
            ) as resp:
                return resp.read()
        except (TimeoutError, urllib.error.URLError) as err:
            if attempt == MAX_RETRIES:
                raise
            wait = 10 * attempt
            print(f"  offset {offset}: {err}. Retrying in {wait}s")
            time.sleep(wait)
    raise RuntimeError("unreachable")


def fetch_year(year: int) -> None:
    dataset = dataset_for_year(year)
    where = where_for_year(year)
    query_id = f"{dataset}\n{where}\n{dataset_version(dataset)}\n"

    year_dir = OUT_DIR / str(year)
    query_file = year_dir / "_query.txt"
    if year_dir.exists():
        saved = query_file.read_text() if query_file.exists() else None
        if saved != query_id:
            print(f"{year}: query changed or NYPD published an update, re-downloading")
            shutil.rmtree(year_dir)
    year_dir.mkdir(parents=True, exist_ok=True)
    query_file.write_text(query_id)

    page = 0
    while True:
        path = year_dir / f"page_{page:03d}.csv"
        if path.exists():
            # Saved on an earlier run with this same query.
            rows = path.read_bytes().count(b"\n") - 1
            if rows < PAGE_SIZE:
                return
            page += 1
            continue

        body = fetch_page(dataset, where, page * PAGE_SIZE)
        rows = body.count(b"\n") - 1  # minus the header line
        if rows <= 0:
            if page == 0:
                print(f"{year}: no rows returned")
            return
        path.write_bytes(body)
        print(f"{year} page {page}: {rows:,} rows")
        if rows < PAGE_SIZE:
            return
        page += 1
        time.sleep(1)  # be polite to the free API


def main() -> None:
    for year in range(FIRST_YEAR, date.today().year + 1):
        fetch_year(year)
    print("done")


if __name__ == "__main__":
    main()
