"""Second look: questions raised by the first inspection.

1. What drove the jump after 2023? (offenses by year)
2. What is hiding inside vague offense labels? (detailed descriptions)
3. Are times real, or defaulted to midnight? (time precision)
4. Is "125 STREET" one station or several? (locations behind a name)
"""

import duckdb

con = duckdb.connect()
con.sql("""
    CREATE VIEW raw AS
    SELECT *, substr(cmplnt_fr_dt, 1, 4) AS year
    FROM read_csv('data/raw/complaints/*/*.csv', all_varchar = true, union_by_name = true)
""")


def show(title: str, query: str) -> None:
    print(f"\n=== {title} ===")
    con.sql(query).show(max_rows=40, max_width=250)


show("1. Top offenses by year", """
    PIVOT (
        SELECT ofns_desc, year FROM raw
        WHERE ofns_desc IN (
            SELECT ofns_desc FROM raw GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 14
        )
    )
    ON year USING COUNT(*)
    GROUP BY ofns_desc
    ORDER BY ofns_desc
""")

show("2. What is inside the vague labels?", """
    SELECT ofns_desc, pd_desc, COUNT(*) AS rows
    FROM raw
    WHERE ofns_desc IN (
        'OTHER OFFENSES RELATED TO THEFT', 'FORGERY', 'ADMINISTRATIVE CODE',
        'OFFENSES AGAINST PUBLIC ADMINI', 'MISCELLANEOUS PENAL LAW'
    )
    GROUP BY ofns_desc, pd_desc
    QUALIFY ROW_NUMBER() OVER (PARTITION BY ofns_desc ORDER BY COUNT(*) DESC) <= 4
    ORDER BY ofns_desc, rows DESC
""")

show("3. How precise are the times?", """
    SELECT
        COUNT(*) FILTER (WHERE cmplnt_fr_tm = '00:00:00')            AS exactly_midnight,
        COUNT(*) FILTER (WHERE cmplnt_fr_tm = '12:00:00')            AS exactly_noon,
        COUNT(*) FILTER (WHERE substr(cmplnt_fr_tm, 4, 5) = '00:00') AS on_the_hour,
        COUNT(*) FILTER (WHERE substr(cmplnt_fr_tm, 4, 2) IN ('00', '30')) AS on_hour_or_half,
        COUNT(*)                                                     AS all_rows
    FROM raw
""")

show("4. Where do '125 STREET' complaints actually happen?", """
    SELECT
        ROUND(TRY_CAST(latitude AS DOUBLE), 3)  AS lat,
        ROUND(TRY_CAST(longitude AS DOUBLE), 3) AS lon,
        transit_district,
        COUNT(*) AS rows
    FROM raw
    WHERE station_name = '125 STREET'
    GROUP BY ALL
    ORDER BY rows DESC
    LIMIT 10
""")

show("5. Latest complaint date in the data", """
    SELECT MAX(cmplnt_fr_dt) AS latest FROM raw
""")
