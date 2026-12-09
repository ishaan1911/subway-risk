
"""Read the model's station results, with the caveats attached.

Questions:
1. How many stations clearly differ from the citywide rate (after hour of
   week), and how many are indistinguishable from average?
2. Which stations sit furthest above and below, with uncertainty?
3. Are the stations furthest above mostly transfer hubs? Hubs look riskier
   per entry because people transferring inside them are not counted.
4. Partial pooling in action: where do the stations with the highest RAW
   rates end up after pooling?
5. What does the hour pattern mean for one station: 8am vs 2am?

"Clearly above" means at least 95% of the posterior draws put the station
above the citywide rate. This is an internal check, not a ranking to publish.

Run:
    uv run scripts/explore_results.py            (all victim crimes)
    uv run scripts/explore_results.py --serious
"""

import json
import sys
from pathlib import Path

import duckdb
import numpy as np

OUTCOME = "serious" if "--serious" in sys.argv else "crimes"
DRAWS = Path(f"data/model/draws_{OUTCOME}.npz")
RATES = f"data/model/station_hour_rates_{OUTCOME}.parquet"
CELLS = "data/clean/station_hour_year.parquet"
STATIONS_RAW = Path("data/raw/stations/stations.json")


def main() -> None:
    d = np.load(DRAWS)
    ids = d["station_ids"]
    eff = d["station_effect"]                      # draws x stations, log scale
    years = [int(y) for y in d["train_years"]]

    meta = {}
    for r in json.loads(STATIONS_RAW.read_text()):
        n = int(r.get("number_of_stations_in_complex") or 1)
        meta[str(r["complex_id"])] = (r.get("stop_name"), r.get("daytime_routes"), r.get("borough"), n)

    factor = np.exp(eff)
    mid = np.median(factor, axis=0)
    lo, hi = np.percentile(factor, [5, 95], axis=0)
    p_above = (eff > 0).mean(axis=0)

    con = duckdb.connect()
    raw = dict(con.sql(f"""
        SELECT complex_id, SUM({OUTCOME}) / NULLIF(SUM(entries), 0) * 1e6
        FROM read_parquet('{CELLS}') WHERE year IN ({",".join(map(str, years))})
        GROUP BY 1
    """).fetchall())
    counts = dict(con.sql(f"""
        SELECT complex_id, SUM({OUTCOME}) FROM read_parquet('{CELLS}')
        WHERE year IN ({",".join(map(str, years))}) GROUP BY 1
    """).fetchall())

    rows = []
    for j, sid in enumerate(ids):
        name, routes, boro, n_st = meta.get(str(sid), ("?", "", "", 1))
        rows.append((str(sid), name, routes, boro, n_st > 1, round(float(counts.get(str(sid), 0) or 0), 1),
                     raw.get(str(sid)), float(mid[j]), float(lo[j]), float(hi[j]), float(p_above[j])))
    con.sql("""CREATE TABLE s (complex_id VARCHAR, station VARCHAR, routes VARCHAR, borough VARCHAR,
               hub BOOLEAN, crimes DOUBLE, raw_rate DOUBLE, factor DOUBLE, factor_lo DOUBLE,
               factor_hi DOUBLE, p_above DOUBLE)""")
    con.executemany("INSERT INTO s VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    # Reliability flags from build_rates.py (shared crimes, very low entries).
    con.sql("""CREATE TABLE s2 AS SELECT s.*, f.pct_from_default_points AS pct_shared,
               f.avg_yearly_entries AS yearly_entries
               FROM s LEFT JOIN read_parquet('data/clean/stations.parquet') f USING (complex_id)""")
    con.sql("DROP TABLE s"); con.sql("ALTER TABLE s2 RENAME TO s")

    def show(title, q, n=20):
        print(f"\n=== {title} ===")
        con.sql(q).show(max_rows=n, max_width=220)

    print(f"outcome: {OUTCOME}; training years {years}; {len(ids)} stations")
    show("1. How many stations clearly differ from the citywide rate?", """
        SELECT
            COUNT(*) FILTER (WHERE p_above >= 0.95)                  AS clearly_above,
            COUNT(*) FILTER (WHERE p_above <= 0.05)                  AS clearly_below,
            COUNT(*) FILTER (WHERE p_above > 0.05 AND p_above < 0.95) AS not_distinguishable,
            COUNT(*)                                                  AS stations
        FROM s
    """)

    cols = """station, routes, borough, hub, crimes, ROUND(raw_rate, 2) AS raw_rate,
              ROUND(factor, 2) AS factor, ROUND(factor_lo, 2) AS lo90, ROUND(factor_hi, 2) AS hi90,
              pct_shared, yearly_entries"""
    show("2a. Furthest above the citywide rate (factor = multiple of citywide, same hour)",
         f"SELECT {cols} FROM s ORDER BY factor DESC LIMIT 15", 15)
    show("2b. Furthest below", f"SELECT {cols} FROM s ORDER BY factor ASC LIMIT 15", 15)

    show("3. Transfer hubs vs single stations (hubs undercount riders, inflating their rate)", """
        SELECT hub, COUNT(*) AS stations, ROUND(median(factor), 2) AS median_factor,
               COUNT(*) FILTER (WHERE p_above >= 0.95) AS clearly_above
        FROM s GROUP BY hub ORDER BY hub
    """)

    show("4. Pooling in action: the 10 highest RAW rates and where pooling puts them", f"""
        SELECT {cols},
               RANK() OVER (ORDER BY raw_rate DESC) AS raw_rank,
               RANK() OVER (ORDER BY factor DESC)   AS pooled_rank
        FROM s QUALIFY raw_rank <= 10 ORDER BY raw_rank
    """, 10)

    busiest = con.sql("SELECT complex_id, station, routes FROM s ORDER BY crimes DESC LIMIT 1").fetchall()[0]
    show(f"5. One station across the day: {busiest[1]} ({busiest[2]}), Tuesdays, rate per million entries", f"""
        SELECT hour, ROUND(rate_mid, 2) AS rate, ROUND(rate_lo, 2) AS lo90, ROUND(rate_hi, 2) AS hi90
        FROM read_parquet('{RATES}')
        WHERE complex_id = '{busiest[0]}' AND dow = 2 AND hour IN (2, 5, 8, 12, 15, 18, 21, 23)
        ORDER BY hour
    """, 10)


if __name__ == "__main__":
    main()
