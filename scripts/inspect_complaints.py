"""First look at the raw complaint data. Nothing is changed, we only ask questions."""

import duckdb

con = duckdb.connect()

# DuckDB reads every CSV page as one table, no loading step needed.
con.sql("""
    CREATE VIEW raw AS
    SELECT * FROM read_csv('data/raw/complaints/*/*.csv', all_varchar = true, union_by_name = true)
""")

def show(title: str, query: str) -> None:
    print(f"\n=== {title} ===")
    con.sql(query).show(max_rows=30)

show("How many rows?", "SELECT COUNT(*) AS rows FROM raw")

show("Which columns exist?", "DESCRIBE raw")

show("Rows per year", """
    SELECT substr(cmplnt_fr_dt, 1, 4) AS year, COUNT(*) AS rows
    FROM raw GROUP BY year ORDER BY year
""")

# NYPD writes missing values as the text '(null)', so count both kinds as missing.
show("How often is each key field missing?", """
    SELECT
        ROUND(100 * AVG((coalesce(station_name, '(null)') = '(null)')::INT), 1)  AS pct_no_station,
        ROUND(100 * AVG((coalesce(cmplnt_fr_tm, '(null)') = '(null)')::INT), 1)  AS pct_no_time,
        ROUND(100 * AVG((coalesce(latitude, '(null)') = '(null)')::INT), 1)      AS pct_no_location
    FROM raw
""")

show("Station named vs subway premise (how do the two filters overlap?)", """
    SELECT
        coalesce(station_name, '(null)') != '(null)' AS has_station,
        prem_typ_desc = 'TRANSIT - NYC SUBWAY'       AS subway_premise,
        COUNT(*) AS rows
    FROM raw GROUP BY ALL ORDER BY rows DESC
""")

show("Premise types (where did it happen?)", """
    SELECT prem_typ_desc, COUNT(*) AS rows
    FROM raw GROUP BY prem_typ_desc ORDER BY rows DESC LIMIT 15
""")

show("Most common station names (look for spelling variants)", """
    SELECT station_name, COUNT(*) AS rows
    FROM raw GROUP BY station_name ORDER BY rows DESC LIMIT 25
""")

show("How many distinct station names?", """
    SELECT COUNT(DISTINCT station_name) AS distinct_names FROM raw
""")

show("Offense types", """
    SELECT ofns_desc, law_cat_cd, COUNT(*) AS rows
    FROM raw GROUP BY ALL ORDER BY rows DESC LIMIT 20
""")

show("Hour of day (watch for suspicious spikes at midnight or noon)", """
    SELECT substr(cmplnt_fr_tm, 1, 2) AS hour, COUNT(*) AS rows
    FROM raw GROUP BY hour ORDER BY hour
""")
