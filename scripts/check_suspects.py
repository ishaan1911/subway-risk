"""Check suspicious station results before trusting them.

Two patterns in the model output look like data artifacts, not safety:
1. Sibling stations with the same generic name split oddly: 145 St (1) is
   among the highest while 145 St (A C B D) is among the lowest; Canal St
   (A C E) shows 1 crime in three years. Suspect: the station matcher gave
   all crimes with a generic NYPD name to one sibling.
2. Broad Channel has the highest rate by far, with very few entries.
   Suspect: few people enter there, but crimes on passing trains get
   recorded at it, so the rate per entry is inflated.

Run:
    uv run scripts/check_suspects.py
"""

import duckdb

MATCHED = "data/clean/incidents_matched.parquet"
CELLS = "data/clean/station_hour_year.parquet"
STATIONS = "data/clean/stations.parquet"
GENERIC = ["145 STREET", "CANAL STREET", "72 STREET", "23 STREET", "50 STREET", "86 STREET"]

con = duckdb.connect()


def show(title, q, n=40):
    print(f"\n=== {title} ===")
    con.sql(q).show(max_rows=n, max_width=220)


names = ", ".join(f"'{n}'" for n in GENERIC)
show("1. Where do crimes with generic NYPD names go, and how were they matched?", f"""
    SELECT nypd_station_name, mta_stop_name, mta_routes, match_method, ROUND(SUM(weight), 1) AS crimes
    FROM read_parquet('{MATCHED}')
    WHERE nypd_station_name IN ({names}) AND year(occurred_at) BETWEEN 2022 AND 2024
    GROUP BY ALL ORDER BY nypd_station_name, crimes DESC
""")

show("1b. Same stations: share of their 2022 to 2024 crimes that came from default points", f"""
    SELECT mta_stop_name, mta_routes, ROUND(SUM(weight), 1) AS crimes,
           ROUND(100.0 * SUM(weight) FILTER (WHERE default_point) / SUM(weight), 1) AS pct_from_default_points
    FROM read_parquet('{MATCHED}')
    WHERE year(occurred_at) BETWEEN 2022 AND 2024
      AND mta_stop_name IN ('145 St', 'Canal St', '72 St', '23 St', '50 St', '86 St')
    GROUP BY ALL ORDER BY mta_stop_name, crimes DESC
""")

show("2. Broad Channel: entries and crimes per year", f"""
    SELECT c.year, ROUND(SUM(c.entries)) AS entries, SUM(c.crimes) AS crimes,
           ROUND(SUM(c.crimes) / NULLIF(SUM(c.entries), 0) * 1e6, 1) AS rate_per_million
    FROM read_parquet('{CELLS}') c JOIN read_parquet('{STATIONS}') s USING (complex_id)
    WHERE s.station = 'Broad Channel'
    GROUP BY 1 ORDER BY 1
""")

show("2b. Broad Channel: which NYPD names and offenses end up there (2022 to 2024)", f"""
    SELECT nypd_station_name, match_method, offense, ROUND(SUM(weight), 1) AS crimes
    FROM read_parquet('{MATCHED}')
    WHERE mta_stop_name = 'Broad Channel' AND year(occurred_at) BETWEEN 2022 AND 2024
    GROUP BY ALL ORDER BY crimes DESC
""", 20)
