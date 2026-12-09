"""Join crimes with ridership: the first per-ride rates.

For every station complex, year, day of week and hour, count
  - entries:  people who entered the station (MTA ridership)
  - crimes:   victim crimes placed at that station (all tiers)
  - serious:  serious-tier crimes
Rate = crimes / entries x 1,000,000  (crimes per million entries).

Decisions applied here (see CLAUDE.md):
- Same time window for both: from the first ridership hour (2017-01-13)
  to the crime cutoff. Crimes before 2017-01-13 are dropped and counted.
- Every station x year x hour-of-week cell exists, even with no riders or
  no crimes. A missing ridership row means zero entries, not unknown.
- Unresolved crimes (no station) count in citywide totals only.
- 2020 and 2021 are kept but flagged, so later steps can choose to
  include or exclude them.

Output:
  data/clean/station_hour_year.parquet   one row per complex, year, day of week, hour
  data/clean/stations.parquet            complex names, routes, coordinates

Run:
    uv run scripts/build_rates.py
"""

import json
from pathlib import Path

import duckdb

MATCHED = "data/clean/incidents_matched.parquet"
RIDERSHIP = "data/raw/ridership/*/*.parquet"
STATIONS_RAW = Path("data/raw/stations/stations.json")
OUT = "data/clean/station_hour_year.parquet"
STATIONS_OUT = "data/clean/stations.parquet"
PANDEMIC_YEARS = (2020, 2021)


def main() -> None:
    con = duckdb.connect()

    # Window: first ridership hour up to the end of the crime data.
    start, end = con.sql(f"""
        SELECT (SELECT MIN(hour_start) FROM read_parquet('{RIDERSHIP}')),
               (SELECT MAX(occurred_at)::DATE + 1 FROM read_parquet('{MATCHED}'))
    """).fetchall()[0]
    print(f"window: {start} up to {end}")

    # Station list: one row per complex that has ridership.
    stations = [
        {"complex_id": str(r["complex_id"]), "station": r.get("stop_name"),
         "routes": r.get("daytime_routes"), "borough": r.get("borough"),
         "lat": float(r["latitude"]), "lon": float(r["longitude"])}
        for r in json.loads(STATIONS_RAW.read_text())
        if r.get("latitude") and r.get("longitude")
    ]
    tmp = Path(STATIONS_OUT).with_suffix(".json")
    tmp.write_text(json.dumps(stations))
    # Two reliability flags per station, for the website and the write-up:
    # - pct_from_default_points: share of its crimes placed by votes rather than
    #   by its own coordinates (shared with sibling stations). High = less certain.
    # - avg_yearly_entries: very low entries (for example Broad Channel, a
    #   transfer point where few people enter) make the per-entry rate overstate
    #   risk for people passing through.
    con.sql(f"""
        COPY (
            WITH flags AS (
                SELECT complex_id,
                       ROUND(100.0 * SUM(weight) FILTER (WHERE default_point) / SUM(weight), 1)
                           AS pct_from_default_points
                FROM read_parquet('{MATCHED}') WHERE complex_id IS NOT NULL GROUP BY 1
            ),
            riders AS (
                SELECT station_complex_id AS complex_id,
                       SUM(entries) / COUNT(DISTINCT year(hour_start)) AS avg_yearly_entries
                FROM read_parquet('{RIDERSHIP}') GROUP BY 1
            )
            SELECT s.*, coalesce(f.pct_from_default_points, 0) AS pct_from_default_points,
                   ROUND(r.avg_yearly_entries) AS avg_yearly_entries
            FROM read_json('{tmp}') s
            JOIN riders r USING (complex_id)
            LEFT JOIN flags f USING (complex_id)
        ) TO '{STATIONS_OUT}' (FORMAT parquet)
    """)
    tmp.unlink()

    con.sql(f"""
        COPY (
            WITH
            riders AS (
                SELECT station_complex_id AS complex_id,
                       year(hour_start)       AS year,
                       dayofweek(hour_start)  AS dow,     -- 0 = Sunday ... 6 = Saturday
                       hour(hour_start)       AS hour,
                       SUM(entries)           AS entries
                FROM read_parquet('{RIDERSHIP}')
                WHERE hour_start >= '{start}' AND hour_start < '{end}'
                GROUP BY ALL
            ),
            crimes AS (
                SELECT complex_id,
                       year(occurred_at)      AS year,
                       dayofweek(occurred_at) AS dow,
                       hour(occurred_at)      AS hour,
                       SUM(weight)                                 AS crimes,
                       SUM(weight) FILTER (WHERE tier = 'serious') AS serious
                FROM read_parquet('{MATCHED}')
                WHERE complex_id IS NOT NULL
                  AND occurred_at >= '{start}' AND occurred_at < '{end}'
                GROUP BY ALL
            ),
            -- Every complex x year x day x hour, so empty cells are explicit zeros.
            grid AS (
                SELECT s.complex_id, y.year, d.dow, h.hour
                FROM read_parquet('{STATIONS_OUT}') s
                CROSS JOIN (SELECT DISTINCT year FROM riders) y
                CROSS JOIN range(7)  d(dow)
                CROSS JOIN range(24) h(hour)
            )
            SELECT
                g.complex_id, g.year, g.dow, g.hour,
                coalesce(r.entries, 0)::DOUBLE AS entries,
                coalesce(c.crimes, 0)::DOUBLE  AS crimes,   -- can be fractional: shared crimes
                coalesce(c.serious, 0)::DOUBLE AS serious,
                g.year IN {PANDEMIC_YEARS} AS pandemic_year
            FROM grid g
            LEFT JOIN riders r USING (complex_id, year, dow, hour)
            LEFT JOIN crimes c USING (complex_id, year, dow, hour)
        ) TO '{OUT}' (FORMAT parquet)
    """)
    print(f"wrote {OUT} and {STATIONS_OUT}")
    checks(con, start, end)


def checks(con: duckdb.DuckDBPyConnection, start, end) -> None:
    t = f"read_parquet('{OUT}')"

    def show(title: str, query: str, rows: int = 30) -> None:
        print(f"\n=== {title} ===")
        con.sql(query).show(max_rows=rows, max_width=220)

    show("Do the totals reconcile?", f"""
        SELECT
            (SELECT ROUND(SUM(weight), 3) FROM read_parquet('{MATCHED}')
              WHERE complex_id IS NOT NULL AND occurred_at >= '{start}' AND occurred_at < '{end}')
                                                    AS placed_crimes_in_window,
            (SELECT ROUND(SUM(crimes), 3) FROM {t}) AS crimes_in_table,
            (SELECT COUNT(DISTINCT complaint_id) FROM read_parquet('{MATCHED}') WHERE occurred_at < '{start}')
                                                    AS dropped_before_window,
            (SELECT COUNT(*) FROM read_parquet('{MATCHED}')
              WHERE complex_id IS NULL AND occurred_at >= '{start}')
                                                    AS unresolved_in_window,
            (SELECT ROUND(SUM(entries)) FROM read_parquet('{RIDERSHIP}')
              WHERE hour_start >= '{start}' AND hour_start < '{end}')
                                                    AS entries_in_ridership,
            (SELECT ROUND(SUM(entries)) FROM {t})   AS entries_in_table,
            (SELECT COUNT(*) FROM {t})              AS cells
    """)

    show("Crimes in cells with zero recorded entries (rate would be infinite)", f"""
        SELECT pandemic_year, COUNT(*) AS cells, ROUND(SUM(crimes), 1) AS crimes,
               ROUND(100.0 * SUM(crimes) / (SELECT SUM(crimes) FROM {t}), 2) AS pct_of_crimes
        FROM {t} WHERE entries = 0 AND crimes > 0
        GROUP BY 1 ORDER BY 1
    """)

    show("Citywide per-ride rate by year (crimes per million entries)", f"""
        WITH unresolved AS (
            SELECT year(occurred_at) AS year, COUNT(*) AS n
            FROM read_parquet('{MATCHED}')
            WHERE complex_id IS NULL AND occurred_at >= '{start}' AND occurred_at < '{end}'
            GROUP BY 1
        )
        SELECT t.year,
               ROUND(SUM(entries) / 1e6)                                   AS million_entries,
               ROUND(SUM(crimes) + coalesce(ANY_VALUE(u.n), 0))            AS crimes_incl_unresolved,
               ROUND(SUM(serious))                                         AS serious,
               ROUND((SUM(crimes) + coalesce(ANY_VALUE(u.n), 0)) / SUM(entries) * 1e6, 2) AS rate_all,
               ROUND(SUM(serious) / SUM(entries) * 1e6, 3)                 AS rate_serious,
               ANY_VALUE(pandemic_year)                                    AS pandemic
        FROM {t} t LEFT JOIN unresolved u USING (year)
        GROUP BY t.year ORDER BY t.year
    """)

    show("Hour of day, citywide, excluding pandemic years: is risk per ride flat?", f"""
        SELECT hour,
               ROUND(100.0 * SUM(entries) / SUM(SUM(entries)) OVER (), 1) AS pct_of_entries,
               ROUND(100.0 * SUM(crimes)  / SUM(SUM(crimes))  OVER (), 1) AS pct_of_crimes,
               ROUND(SUM(crimes) / NULLIF(SUM(entries), 0) * 1e6, 2)      AS rate_all,
               ROUND(SUM(serious) / NULLIF(SUM(entries), 0) * 1e6, 3)     AS rate_serious
        FROM {t} WHERE NOT pandemic_year
        GROUP BY hour ORDER BY hour
    """)


if __name__ == "__main__":
    main()
