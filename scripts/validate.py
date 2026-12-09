"""Data checks that stop the pipeline when something is wrong.

Two kinds of checks:
- Pandera schemas: rules about each table on its own (types, ranges,
  allowed values, unique keys). Pandera reports every failing rule and
  example rows, instead of stopping at the first problem.
- Cross-table checks in DuckDB: rules that compare tables (crimes in the
  rates table must equal placed crimes, entries must equal ridership).

Thresholds are deliberately loose bounds, not exact counts, because the
data grows every week. They catch the failures we have actually met:
a filter that matched the whole city, empty downloads, the '(null)'
text trap, stations that failed to load, a sampler that did not converge.

Run one stage or all:
    uv run scripts/validate.py --stage clean
    uv run scripts/validate.py --stage match
    uv run scripts/validate.py --stage rates
    uv run scripts/validate.py --stage model
    uv run scripts/validate.py              (all stages)
Exit code 1 if any check fails, so automation stops there.
"""

import json
import sys
from datetime import date, datetime
from pathlib import Path

import duckdb
import pandera.pandas as pa
from pandera.errors import SchemaErrors

SERIOUS = ["101", "103", "104", "105", "106", "116", "124"]
OTHER_VICTIM = ["109", "230", "233", "238", "341", "344", "355", "578"]
NYC = {"lat": (40.45, 40.95), "lon": (-74.30, -73.65)}  # generous box around the subway

con = duckdb.connect()
failures: list[str] = []


def df(query: str):
    return con.sql(query).df()


def run_schema(name: str, schema: pa.DataFrameSchema, frame) -> None:
    try:
        schema.validate(frame, lazy=True)  # lazy: collect every failure, not just the first
        print(f"  ok      {name}: schema ({len(frame):,} rows)")
    except SchemaErrors as err:
        cases = err.failure_cases
        print(f"  FAILED  {name}: {len(cases)} problems")
        print(cases[["column", "check", "failure_case"]].head(10).to_string(index=False))
        failures.append(f"{name}: schema")


def check(name: str, ok: bool, detail: str) -> None:
    print(f"  {'ok    ' if ok else 'FAILED'}  {name}: {detail}")
    if not ok:
        failures.append(name)


def stage_clean() -> None:
    print("\n[clean] data/clean/incidents.parquet")
    t = "read_parquet('data/clean/incidents.parquet')"
    frame = df(f"SELECT complaint_id, occurred_at, offense_code, tier, lat, lon FROM {t}")
    run_schema("incidents", pa.DataFrameSchema({
        "complaint_id": pa.Column(str, unique=True, nullable=False),
        "occurred_at": pa.Column("datetime64[us]", [
            pa.Check.ge(datetime(2017, 1, 1)), pa.Check.le(datetime.combine(date.today(), datetime.min.time())),
        ], nullable=False),
        "offense_code": pa.Column(str, pa.Check.isin(SERIOUS + OTHER_VICTIM)),
        "tier": pa.Column(str, pa.Check.isin(["serious", "other"])),
        "lat": pa.Column(float, pa.Check.in_range(*NYC["lat"])),
        "lon": pa.Column(float, pa.Check.in_range(*NYC["lon"])),
    }, coerce=True), frame)

    per_year = con.sql(f"""
        SELECT year(occurred_at) AS y, COUNT(*) AS n FROM {t}
        WHERE year(occurred_at) < year(current_date) GROUP BY 1
    """).fetchall()
    bad = [(y, n) for y, n in per_year if not 2_000 <= n <= 15_000]
    check("victim crimes per full year between 2,000 and 15,000", not bad,
          f"outside the range: {bad}" if bad else f"{len(per_year)} years in range")
    # The text '(null)' must never survive as a value (see CLAUDE.md quirks).
    nulls = con.sql(f"SELECT COUNT(*) FROM {t} WHERE nypd_station_name = '(null)'").fetchall()[0][0]
    check("no '(null)' text left as a station name", nulls == 0, f"{nulls} rows")


def stage_match() -> None:
    print("\n[match] data/clean/incidents_matched.parquet")
    t = "read_parquet('data/clean/incidents_matched.parquet')"
    frame = df(f"SELECT complaint_id, complex_id, weight, match_method FROM {t}")
    run_schema("incidents_matched", pa.DataFrameSchema({
        "complaint_id": pa.Column(str, nullable=False),
        "complex_id": pa.Column(str, nullable=True),
        "weight": pa.Column(float, [pa.Check.gt(0), pa.Check.le(1)]),
        "match_method": pa.Column(str, pa.Check.isin([
            "close_and_named", "name_nearby", "unique_name_far", "distance_only", "override",
            "learned_name_district", "learned_name", "unique_name", "unresolved"])),
    }, coerce=True), frame)

    n_in, n_ids, bad_w = con.sql(f"""
        WITH w AS (SELECT complaint_id, SUM(weight) AS s FROM {t} GROUP BY 1)
        SELECT (SELECT COUNT(*) FROM read_parquet('data/clean/incidents.parquet')),
               COUNT(*), COUNT(*) FILTER (WHERE abs(s - 1) > 1e-9) FROM w
    """).fetchall()[0]
    check("every crime kept exactly once", n_in == n_ids, f"{n_in:,} in, {n_ids:,} out")
    check("every crime's shares add up to 1", bad_w == 0, f"{bad_w} crimes off")
    share = con.sql(f"SELECT coalesce(SUM(weight) FILTER (WHERE complex_id IS NULL), 0) / SUM(weight) FROM {t}").fetchall()[0][0]
    check("unresolved crimes at most 5%", share <= 0.05, f"{share:.1%}")
    stray = con.sql(f"""
        SELECT COUNT(DISTINCT complex_id) FROM {t}
        WHERE complex_id IS NOT NULL AND complex_id NOT IN (
            SELECT DISTINCT station_complex_id FROM read_parquet('data/raw/ridership/*/*.parquet'))
    """).fetchall()[0][0]
    check("every matched station has ridership", stray == 0, f"{stray} stations without riders")


def stage_rates() -> None:
    print("\n[rates] data/clean/station_hour_year.parquet and stations.parquet")
    t = "read_parquet('data/clean/station_hour_year.parquet')"
    frame = df(f"SELECT complex_id, year, dow, hour, entries, crimes, serious FROM {t}")
    run_schema("station_hour_year", pa.DataFrameSchema({
        "complex_id": pa.Column(str),
        "year": pa.Column(int, pa.Check.in_range(2017, date.today().year)),
        "dow": pa.Column(int, pa.Check.in_range(0, 6)),
        "hour": pa.Column(int, pa.Check.in_range(0, 23)),
        "entries": pa.Column(float, pa.Check.ge(0)),
        "crimes": pa.Column(float, pa.Check.ge(0)),
        "serious": pa.Column(float, pa.Check.ge(0)),
    }, checks=[pa.Check(lambda d: d["serious"] <= d["crimes"] + 1e-9, name="serious <= crimes")],
        unique=["complex_id", "year", "dow", "hour"], coerce=True), frame)

    stations = df("SELECT complex_id, lat, lon, avg_yearly_entries FROM read_parquet('data/clean/stations.parquet')")
    run_schema("stations", pa.DataFrameSchema({
        "complex_id": pa.Column(str, unique=True),
        "lat": pa.Column(float, pa.Check.in_range(*NYC["lat"])),
        "lon": pa.Column(float, pa.Check.in_range(*NYC["lon"])),
        "avg_yearly_entries": pa.Column(float, pa.Check.gt(0)),
    }, coerce=True), stations)
    check("station count between 400 and 450", 400 <= len(stations) <= 450, f"{len(stations)} stations")

    in_table, placed = con.sql(f"""
        SELECT (SELECT SUM(crimes) FROM {t}),
               (SELECT SUM(weight) FROM read_parquet('data/clean/incidents_matched.parquet')
                WHERE complex_id IS NOT NULL
                  AND occurred_at >= (SELECT MIN(hour_start) FROM read_parquet('data/raw/ridership/*/*.parquet'))
                  AND occurred_at < (SELECT MAX(occurred_at)::DATE + 1 FROM read_parquet('data/clean/incidents.parquet')))
    """).fetchall()[0]
    check("crimes in rates table equal placed crimes", abs(in_table - placed) < 1e-6,
          f"{in_table:,.1f} vs {placed:,.1f}")
    e_table, e_raw = con.sql(f"""
        SELECT (SELECT SUM(entries) FROM {t}),
               (SELECT SUM(entries) FROM read_parquet('data/raw/ridership/*/*.parquet')
                WHERE hour_start < (SELECT MAX(occurred_at)::DATE + 1 FROM read_parquet('data/clean/incidents.parquet')))
    """).fetchall()[0]
    check("entries in rates table equal ridership", abs(float(e_table) - float(e_raw)) < 1,
          f"{float(e_table):,.0f} vs {float(e_raw):,.0f}")


def stage_model() -> None:
    for outcome in ("crimes", "serious"):
        print(f"\n[model] {outcome}")
        path = Path(f"data/model/backtest_{outcome}.json")
        if not path.exists():
            check(f"{outcome}: backtest results exist", False, f"{path} missing")
            continue
        r = json.loads(path.read_text())
        fits = {f"published {r.get('chosen_model')}": r.get("diagnostics", {}),
                **{f"backtest {k}": d for k, d in r.get("backtest_diagnostics", {}).items()}}
        for label, d in fits.items():
            ok = d.get("max_r_hat", 9) < 1.01 and d.get("min_ess_bulk", 0) > 400 and d.get("divergences", 1) == 0
            check(f"{outcome}: sampler healthy ({label})", ok,
                  f"r_hat {d.get('max_r_hat', float('nan')):.3f}, ESS {d.get('min_ess_bulk', float('nan')):.0f}, "
                  f"divergences {d.get('divergences')}")
        ll = r["log_likelihood"]
        check(f"{outcome}: chosen model beats 'hour only' on the held-out year",
              ll["bayesian_model"] > ll["hour_only"], f"{ll['bayesian_model'] - ll['hour_only']:+.1f}")
        cov = r["station_total_coverage_90"]
        check(f"{outcome}: 90% ranges cover 80% to 97% of stations", 0.80 <= cov <= 0.97, f"{cov:.0%}")

        ordered = [pa.Check(lambda d: (d["lo"] <= d["mid"]) & (d["mid"] <= d["hi"]), name="lo <= mid <= hi")]
        positive = {c: pa.Column(float, pa.Check.gt(0)) for c in ("mid", "lo", "hi")}
        rates = df(f"""SELECT rate_mid AS mid, rate_lo AS lo, rate_hi AS hi
                       FROM read_parquet('data/model/station_hour_rates_{outcome}.parquet')""")
        run_schema(f"station_hour_rates_{outcome}", pa.DataFrameSchema(positive, checks=ordered), rates)
        factors = df(f"""SELECT factor AS mid, factor_lo AS lo, factor_hi AS hi, p_above
                         FROM read_parquet('data/model/station_factors_{outcome}.parquet')""")
        run_schema(f"station_factors_{outcome}", pa.DataFrameSchema(
            {**positive, "p_above": pa.Column(float, pa.Check.in_range(0, 1))}, checks=ordered), factors)
        n_city = con.sql(f"SELECT COUNT(*) FROM read_parquet('data/model/city_hour_rates_{outcome}.parquet')").fetchall()[0][0]
        check(f"{outcome}: citywide rate for all 168 hours of the week", n_city == 168, f"{n_city} rows")


STAGES = {"clean": stage_clean, "match": stage_match, "rates": stage_rates, "model": stage_model}

if __name__ == "__main__":
    chosen = [sys.argv[sys.argv.index("--stage") + 1]] if "--stage" in sys.argv else list(STAGES)
    for name in chosen:
        STAGES[name]()
    if failures:
        print(f"\n{len(failures)} check(s) FAILED: {failures}")
        sys.exit(1)
    print("\nAll checks passed.")
