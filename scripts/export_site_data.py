"""Write the small files the website reads.

The browser never sees raw data or posterior draws. Everything heavy is
done here in Python; the site only displays the results.

Format: Arrow IPC streams (.arrow). DuckDB-WASM loads these with its core
engine; reading Parquet in the browser would make it download a Parquet
extension from extensions.duckdb.org at runtime, a third-party server the
site would then depend on. With Arrow the site is fully self-contained.

Output in site/public/data/:
  stations.arrow         one row per station: name, lines, location, the
                         station vs the city over a typical week (with 90%
                         range), a plain-language category, reliability flags
  station_hours.arrow    station x day x hour: rate per million entries with
                         90% range, all victim crimes and serious
  city_hours.arrow       citywide rate per day x hour, weighted by where
                         people actually ride
  station_blocks.arrow   station x time block: how a station's own weekly
                         pattern differs from what its level and borough
                         predict (empty when the simpler model was chosen)
  summary.json           model choice, backtests, calibration, yearly
                         per-ride trend, murder counts for context, and
                         headline numbers for the "How we know" page

Category rules (the station vs the city over the same mix of hours;
"clear" means at least 95% of posterior draws agree on the direction):
  well above   clear and factor >= 2
  above        clear and factor > 1
  around       not clear either way
  below        clear and factor < 1
  well below   clear and factor <= 0.5

Run:
    uv run scripts/export_site_data.py
"""

import csv
import json
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa

OUT = Path("site/public/data")
MODEL = Path("data/model")
MURDERS = Path("config/subway_murders.csv")
LOW_ENTRIES = 250_000      # entries a year; below this, per-entry rates overstate risk
HIGH_SHARED = 40.0         # percent of crimes placed by shared votes

# The shape model's 10 time blocks (same order as fit_model.py). Weekend
# blocks are Saturday and Sunday by the clock, so weekend 12am to 4am means
# Friday and Saturday nights.
BLOCK_LABELS = [
    "Sunday to Thursday nights, 12am to 4am", "weekday mornings, 5am to 8am",
    "weekdays, 9am to 3pm", "weekday rush hour, 4pm to 7pm", "weekday evenings, 8pm to 11pm",
    "Friday and Saturday nights, 12am to 4am", "weekend mornings, 5am to 8am",
    "weekends, 9am to 3pm", "weekends, 4pm to 7pm", "weekend evenings, 8pm to 11pm",
]
LATE_NIGHT_BLOCKS = (0, 5)


def station_blocks(con: duckdb.DuckDBPyConnection) -> None:
    """Station-specific pattern per block (all victim crimes only; the serious
    tier has never passed the bar for the shape model). The multiplier is
    relative to what the station's overall level and its borough's pattern
    predict, so it isolates what is special about this station."""
    d = np.load(MODEL / "draws_crimes.npz")
    rows = []
    if str(d["model"]) == "shape":
        mult = np.exp(d["station_shape"])                       # draws x station x block
        mid = np.median(mult, axis=0)
        lo, hi = np.percentile(mult, [5, 95], axis=0)
        for j, sid in enumerate(d["station_ids"].astype(str)):
            rows += [(sid, k, BLOCK_LABELS[k], float(mid[j, k]), float(lo[j, k]), float(hi[j, k]),
                      k in LATE_NIGHT_BLOCKS) for k in range(10)]
    con.sql("""CREATE TABLE site_station_blocks (complex_id VARCHAR, block INT, label VARCHAR,
               mult DOUBLE, lo DOUBLE, hi DOUBLE, late_night BOOLEAN)""")
    if rows:
        con.executemany("INSERT INTO site_station_blocks VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def category_sql(prefix: str) -> str:
    return f"""CASE WHEN {prefix}p_above >= 0.95 AND {prefix}factor >= 2 THEN 'well above'
                    WHEN {prefix}p_above >= 0.95 THEN 'above'
                    WHEN {prefix}p_above <= 0.05 AND {prefix}factor <= 0.5 THEN 'well below'
                    WHEN {prefix}p_above <= 0.05 THEN 'below'
                    ELSE 'around' END"""


def write_arrow(con: duckdb.DuckDBPyConnection, table: str, path: Path, float32: bool = False) -> None:
    """Arrow IPC stream: the format DuckDB-WASM can load without extensions.
    Decimals and 64-bit numbers become plain types the browser handles easily;
    large tables store rates as 32-bit floats (plenty of precision, half the size)."""
    data = con.sql(f"SELECT * FROM {table}").to_arrow_table()

    def simple(t: pa.DataType) -> pa.DataType:
        if pa.types.is_decimal(t) or pa.types.is_floating(t):
            return pa.float32() if float32 else pa.float64()
        if pa.types.is_integer(t):
            return pa.int32()
        return t
    data = data.cast(pa.schema([pa.field(f.name, simple(f.type)) for f in data.schema]))
    with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_stream(sink, data.schema) as writer:
        writer.write_table(data)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    f = {o: f"read_parquet('{MODEL}/station_factors_{o}.parquet')" for o in ("crimes", "serious")}

    con.sql(f"""
        CREATE TABLE site_stations AS (
            SELECT s.complex_id, s.station, s.routes, s.borough, s.lat, s.lon,
                   {category_sql('a.')} AS category,
                   a.factor, a.factor_lo, a.factor_hi,
                   {category_sql('b.')} AS serious_category,
                   b.factor AS serious_factor, b.factor_lo AS serious_factor_lo, b.factor_hi AS serious_factor_hi,
                   s.avg_yearly_entries,
                   s.pct_from_default_points AS pct_shared,
                   s.avg_yearly_entries < {LOW_ENTRIES} AS low_entries,
                   s.pct_from_default_points >= {HIGH_SHARED} AS shared_heavy
            FROM read_parquet('data/clean/stations.parquet') s
            JOIN {f['crimes']} a USING (complex_id)
            JOIN {f['serious']} b USING (complex_id)
            ORDER BY s.station
        )
    """)
    con.sql(f"""
        CREATE TABLE site_station_hours AS (
            SELECT a.complex_id, a.dow, a.hour,
                   a.rate_mid AS rate, a.rate_lo, a.rate_hi,
                   b.rate_mid AS serious_rate, b.rate_lo AS serious_rate_lo, b.rate_hi AS serious_rate_hi
            FROM read_parquet('{MODEL}/station_hour_rates_crimes.parquet') a
            JOIN read_parquet('{MODEL}/station_hour_rates_serious.parquet') b USING (complex_id, dow, hour)
            ORDER BY complex_id, dow, hour
        )
    """)
    con.sql(f"""
        CREATE TABLE site_city_hours AS (
            SELECT a.dow, a.hour, a.rate_mid AS rate, b.rate_mid AS serious_rate
            FROM read_parquet('{MODEL}/city_hour_rates_crimes.parquet') a
            JOIN read_parquet('{MODEL}/city_hour_rates_serious.parquet') b USING (dow, hour)
            ORDER BY dow, hour
        )
    """)
    write_arrow(con, "site_stations", OUT / "stations.arrow")
    write_arrow(con, "site_station_hours", OUT / "station_hours.arrow", float32=True)
    write_arrow(con, "site_city_hours", OUT / "city_hours.arrow")
    station_blocks(con)
    write_arrow(con, "site_station_blocks", OUT / "station_blocks.arrow")

    data_through = str(con.sql(
        "SELECT MAX(occurred_at)::DATE FROM read_parquet('data/clean/incidents.parquet')").fetchall()[0][0])

    # Per-ride trend by year, straight from the data (no model). Entries count
    # only people who paid or tapped in, so rising fare evasion shrinks the
    # denominator and makes recent per-ride rates look higher than they are.
    years = [dict(zip(("year", "crimes", "serious", "entries", "pandemic"), r)) for r in con.sql("""
        SELECT year, SUM(crimes), SUM(serious), SUM(entries), BOOL_OR(pandemic_year)
        FROM read_parquet('data/clean/station_hour_year.parquet') GROUP BY 1 ORDER BY 1
    """).fetchall()]
    murders = {int(r["year"]): r for r in csv.DictReader(MURDERS.open())}
    for y in years:
        y["year"] = int(y["year"])
        y["rate"] = y["crimes"] / y["entries"] * 1e6
        y["serious_rate"] = y["serious"] / y["entries"] * 1e6
        y["partial"] = y["year"] == int(data_through[:4]) and data_through[5:] < "12-31"
        m = murders.get(y["year"])
        if m:
            y["murders"] = int(m["murders"])
            y["murders_through"] = m["through"]
            y["murders_per_billion"] = int(m["murders"]) / y["entries"] * 1e9
            y["murders_source"] = m["source"]
            y["murders_note"] = m["note"]
        for k in ("crimes", "serious", "entries"):
            y[k] = round(float(y[k]), 1)

    summary = {o: json.loads((MODEL / f"backtest_{o}.json").read_text()) for o in ("crimes", "serious")}
    summary["station_categories"] = dict(con.sql("SELECT category, COUNT(*) FROM site_stations GROUP BY 1").fetchall())
    summary["serious_station_categories"] = dict(
        con.sql("SELECT serious_category, COUNT(*) FROM site_stations GROUP BY 1").fetchall())
    summary["stations"] = int(con.sql("SELECT COUNT(*) FROM site_stations").fetchall()[0][0])
    summary["data_through"] = data_through
    summary["years"] = years
    summary["thresholds"] = {"low_entries": LOW_ENTRIES, "high_shared_pct": HIGH_SHARED}
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))

    for old in OUT.glob("*.parquet"):  # earlier format, no longer used
        old.unlink()
    for p in sorted(OUT.iterdir()):
        print(f"{p.name:24s} {p.stat().st_size / 1024:8.0f} KB")
    print("model:", {o: summary[o]["chosen_model"] for o in ("crimes", "serious")},
          "categories:", summary["station_categories"])


if __name__ == "__main__":
    main()
