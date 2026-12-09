"""Download MTA subway ridership: entries per station per hour.

The raw MTA data has one row per station, per hour, per payment type
(about 1 million rows a month). We ask the API to add up the payment
types, so each row we receive is one station in one hour, and we
compute day of week and hour locally in DuckDB.

Lessons from measuring the API (see CLAUDE.md, known data quirks):
- One request per week keeps each query small enough to finish.
  A month per request timed out.
- Grouping by the raw timestamp is cheaper for the server than
  computing day-of-week and hour there.
- Hourly data starts on 2017-01-13, not 2017-01-01. The start date is
  looked up from the API instead of assumed.

Output: data/raw/ridership/<year>/<week start>.parquet
        plus <week start>.query.txt recording the exact query.
Parquet instead of CSV only changes the file format, not the content,
and keeps about 36 million rows small on disk.

Time window: ridership stops at the same date as the crime data
(read from data/clean/incidents.parquet).

Run:
    uv run scripts/fetch_ridership.py              download
    uv run scripts/fetch_ridership.py --verify     every week downloaded?
    uv run scripts/fetch_ridership.py --coverage   any days missing inside the data?
"""

import json
import os
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path

import certifi
import duckdb

SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
APP_TOKEN = os.environ.get("SOCRATA_APP_TOKEN")

# MTA Subway Hourly Ridership is split across three datasets on data.ny.gov.
DATASETS = [
    (2017, 2019, "t69i-h2me"),
    (2020, 2024, "wujg-7c2s"),
    (2025, 9999, "5wq4-mkjj"),
]
BASE = "https://data.ny.gov/resource/{id}.{fmt}"

REQUIRED = {"transit_timestamp", "station_complex_id", "transit_mode", "ridership"}
PAGE_SIZE = 50_000  # Socrata's safe maximum page size
TIMEOUT_SECONDS = 300
MAX_RETRIES = 4
WORKERS = 4  # parallel requests; keep this small to be polite to the free API
OUT_DIR = Path("data/raw/ridership")
INCIDENTS = Path("data/clean/incidents.parquet")


# ---------- HTTP ----------

def get(url: str) -> bytes:
    request = urllib.request.Request(url)
    if APP_TOKEN:
        request.add_header("X-App-Token", APP_TOKEN)
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(
                request, timeout=TIMEOUT_SECONDS, context=SSL_CONTEXT
            ) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            if err.code == 400:  # our query is wrong; retrying will not help
                raise RuntimeError(f"Bad query: {err.read().decode()[:500]}") from err
            if attempt == MAX_RETRIES:
                raise
            reason = f"HTTP {err.code}"
        except (TimeoutError, urllib.error.URLError) as err:
            if attempt == MAX_RETRIES:
                raise
            reason = f"{type(err).__name__}: {err}"
        wait = 10 * attempt
        print(f"  request failed ({reason}), retrying in {wait}s")
        time.sleep(wait)
    raise RuntimeError("unreachable")


def api(dataset_id: str, fmt: str, params: dict) -> bytes:
    url = BASE.format(id=dataset_id, fmt=fmt) + "?" + urllib.parse.urlencode(params)
    return get(url)


# ---------- Planning ----------

def dataset_for(year: int) -> str:
    for first, last, dataset_id in DATASETS:
        if first <= year <= last:
            return dataset_id
    raise ValueError(year)


def check_columns(dataset_id: str) -> None:
    """Look at one row to confirm the columns we rely on, instead of assuming them."""
    row = json.loads(api(dataset_id, "json", {"$limit": 1}))[0]
    missing = REQUIRED - set(row)
    if missing:
        raise RuntimeError(f"{dataset_id} is missing {missing}. Found: {sorted(row)}")


def ridership_start() -> date:
    """First day with hourly data. Looked up, not assumed (it is 2017-01-13, not 01-01)."""
    first_dataset = DATASETS[0][2]
    rows = json.loads(api(first_dataset, "json", {"$select": "min(transit_timestamp) AS first"}))
    return datetime.fromisoformat(rows[0]["first"][:10]).date()


def crime_cutoff() -> date:
    """First day after the last crime we have. Ridership stops at the same point."""
    last = duckdb.sql(f"SELECT MAX(occurred_at)::DATE FROM '{INCIDENTS}'").fetchall()[0][0]
    return last + timedelta(days=1)


def weekly_chunks(start: date, cutoff: date) -> list[tuple[date, date]]:
    """Seven-day windows from start to cutoff, never crossing a year boundary
    (each year lives in one dataset) and never past the cutoff."""
    chunks = []
    current = start
    while current < cutoff:
        next_year = date(current.year + 1, 1, 1)
        end = min(current + timedelta(days=7), next_year, cutoff)
        chunks.append((current, end))
        current = end
    return chunks


def build_query(start: date, end: date) -> dict:
    return {
        "$select": "station_complex_id, transit_timestamp, sum(ridership) AS entries",
        "$where": (
            f"transit_timestamp >= '{start.isoformat()}T00:00:00' "
            f"AND transit_timestamp < '{end.isoformat()}T00:00:00' "
            "AND transit_mode = 'subway'"  # leave out Staten Island Railway and the tram
        ),
        "$group": "station_complex_id, transit_timestamp",
        "$order": "station_complex_id, transit_timestamp",  # stable order for paging
    }


# ---------- Download ----------

def paths_for(start: date) -> tuple[Path, Path]:
    year_dir = OUT_DIR / str(start.year)
    return year_dir / f"{start.isoformat()}.parquet", year_dir / f"{start.isoformat()}.query.txt"


def fetch_chunk(start: date, end: date) -> str:
    dataset_id = dataset_for(start.year)
    query = build_query(start, end)
    query_id = json.dumps({"dataset": dataset_id, **query}, sort_keys=True)
    out, manifest = paths_for(start)
    if out.exists() and manifest.exists() and manifest.read_text() == query_id:
        return "skipped"

    header: str | None = None
    data_lines: list[str] = []
    offset = 0
    while True:
        body = api(dataset_id, "csv", {**query, "$limit": PAGE_SIZE, "$offset": offset})
        lines = [line for line in body.decode().splitlines() if line]
        header = header or lines[0]
        page_rows = lines[1:]  # every page repeats the header; keep it once
        data_lines.extend(page_rows)
        if len(page_rows) < PAGE_SIZE:
            break
        offset += PAGE_SIZE

    if not data_lines:
        return f"WARNING {start}: no rows (gap in MTA data?)"

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as tmp:
        tmp.write("\n".join([header, *data_lines]) + "\n")
        tmp_path = tmp.name
    try:
        con = duckdb.connect()
        con.sql(f"""
            COPY (
                SELECT
                    station_complex_id::VARCHAR AS station_complex_id,
                    transit_timestamp::TIMESTAMP AS hour_start,
                    entries::DOUBLE AS entries
                FROM read_csv('{tmp_path}', all_varchar = true)
            ) TO '{out}' (FORMAT parquet)
        """)
        rows = con.sql(f"SELECT COUNT(*) FROM '{out}'").fetchall()[0][0]
    finally:
        os.unlink(tmp_path)
    manifest.write_text(query_id)
    return f"{start}: {rows:,} station-hours"


def download() -> None:
    cutoff = crime_cutoff()
    start = ridership_start()
    print(f"ridership window: {start} up to {cutoff} (matches crime cutoff)")
    for _, _, dataset_id in DATASETS:
        check_columns(dataset_id)
    print("columns ok in all three datasets")

    chunks = weekly_chunks(start, cutoff)
    print(f"{len(chunks)} weekly requests, {WORKERS} at a time")
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fetch_chunk, s, e): s for s, e in chunks}
        for future in as_completed(futures):
            done += 1
            result = future.result()
            if result != "skipped":
                print(f"[{done}/{len(chunks)}] {result}")
    print("done. Next: uv run scripts/fetch_ridership.py --coverage")


# ---------- Completeness check ----------

def verify() -> None:
    """Every planned week must have a file made by the current query."""
    cutoff = crime_cutoff()
    start = date(2017, 1, 13)  # known first day; avoids an API call
    chunks = weekly_chunks(start, cutoff)
    missing, stale, empty = [], [], []
    for s, e in chunks:
        out, manifest = paths_for(s)
        expected = json.dumps({"dataset": dataset_for(s.year), **build_query(s, e)}, sort_keys=True)
        if not out.exists():
            missing.append(s)
        elif not manifest.exists() or manifest.read_text() != expected:
            stale.append(s)
        elif duckdb.sql(f"SELECT COUNT(*) FROM '{out}'").fetchall()[0][0] == 0:
            empty.append(s)
    planned = {paths_for(s)[0] for s, _ in chunks}
    extra = [p for p in OUT_DIR.glob("*/*.parquet") if p not in planned]

    print(f"planned weeks:  {len(chunks)}")
    print(f"complete:       {len(chunks) - len(missing) - len(stale) - len(empty)}")
    print(f"missing:        {len(missing)} {[str(d) for d in missing[:10]]}")
    print(f"stale query:    {len(stale)} {[str(d) for d in stale[:10]]}")
    print(f"empty files:    {len(empty)} {[str(d) for d in empty[:10]]}")
    print(f"unexpected:     {len(extra)} {[str(p) for p in extra[:10]]}")
    if missing or stale or empty:
        print("Not complete: rerun uv run scripts/fetch_ridership.py")
        sys.exit(1)  # so automation stops here
    else:
        print("All weeks downloaded with the current query.")


# ---------- Coverage check ----------

def coverage() -> None:
    """Days with data per month. Gaps show up as months with fewer days than expected."""
    duckdb.sql(f"""
        WITH days AS (
            SELECT DISTINCT hour_start::DATE AS day
            FROM read_parquet('{OUT_DIR}/*/*.parquet')
        )
        SELECT
            strftime(day, '%Y-%m')               AS month,
            COUNT(*)                             AS days_with_data,
            day(last_day(MIN(day)))              AS days_in_month,
            MIN(day)                             AS first_day,
            MAX(day)                             AS last_day
        FROM days
        GROUP BY month
        HAVING COUNT(*) < day(last_day(MIN(day)))
        ORDER BY month
    """).show(max_rows=200, max_width=200)
    print("Rows above are months with missing days. Expected: only 2017-01 (data starts on the 13th).")
    duckdb.sql(f"""
        SELECT COUNT(*) AS station_hours,
               COUNT(DISTINCT station_complex_id) AS stations,
               MIN(hour_start) AS first, MAX(hour_start) AS last,
               SUM(entries) AS total_entries
        FROM read_parquet('{OUT_DIR}/*/*.parquet')
    """).show(max_width=200)


if __name__ == "__main__":
    if "--verify" in sys.argv:
        verify()
    elif "--coverage" in sys.argv:
        coverage()
    else:
        download()
