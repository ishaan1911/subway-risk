"""Turn raw complaint pages into one clean Parquet file of victim crimes.

Input:  data/raw/complaints/<year>/*.csv   (never modified)
Output: data/clean/incidents.parquet

Run:
    uv run scripts/clean_complaints.py
    uv run scripts/clean_complaints.py --list-offenses
"""

import sys
from pathlib import Path

import duckdb

RAW = "read_csv('data/raw/complaints/*/*.csv', all_varchar = true, union_by_name = true)"
OUT = Path("data/clean/incidents.parquet")

# Victim crimes, by NYPD offense code (ky_cd).
# We filter on codes, not text labels: the same code can appear under
# several spellings (343 has three), but the code itself never changes.
# Labels here are for humans only.
SERIOUS = {  # violent felonies and the gravest crimes against people
    "101": "Murder",  # not present in subway data so far; kept so it is counted if it appears
    "103": "Negligent homicide",
    "104": "Rape",
    "105": "Robbery",
    "106": "Felony assault",
    "116": "Sex crimes (felony)",
    "124": "Kidnapping",
}
OTHER_VICTIM = {
    "109": "Grand larceny",
    "230": "Jostling",
    "233": "Sex crimes (misdemeanor)",
    "238": "Fraudulent accosting",
    "341": "Petit larceny",
    "344": "Assault 3",
    "355": "Offenses against the person",
    "578": "Harassment 2",
}
# Deliberately excluded: enforcement-driven offenses (fare evasion 343, drugs,
# weapons possession, admin code, public administration), property damage
# (criminal mischief, arson), and fraud or theft with no rider as victim.


def sql_list(codes) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    all_codes = sql_list([*SERIOUS, *OTHER_VICTIM])

    con.sql(f"""
        COPY (
            SELECT
                cmplnt_num                                  AS complaint_id,
                TRY_CAST(substr(cmplnt_fr_dt, 1, 10) AS DATE)
                    + TRY_CAST(cmplnt_fr_tm AS TIME)        AS occurred_at,
                ky_cd                                       AS offense_code,
                ofns_desc                                   AS offense,
                pd_desc                                     AS offense_detail,
                law_cat_cd                                  AS severity,
                CASE WHEN ky_cd IN ({sql_list(SERIOUS)})
                     THEN 'serious' ELSE 'other' END        AS tier,
                NULLIF(station_name, '(null)')              AS nypd_station_name,  -- NYPD's text '(null)' becomes a real NULL
                NULLIF(transit_district, '(null)')          AS transit_district,
                TRY_CAST(latitude AS DOUBLE)                AS lat,
                TRY_CAST(longitude AS DOUBLE)               AS lon
                -- Deliberately not kept: victim and suspect demographics.
            FROM {RAW}
            WHERE
                prem_typ_desc = 'TRANSIT - NYC SUBWAY'
                AND ky_cd IN ({all_codes})
                AND TRY_CAST(latitude AS DOUBLE) IS NOT NULL
                AND TRY_CAST(longitude AS DOUBLE) IS NOT NULL
        ) TO '{OUT}' (FORMAT parquet)
    """)

    print(f"wrote {OUT}")
    check(con)


def check(con: duckdb.DuckDBPyConnection) -> None:
    """Sanity checks. Later these become Pandera rules that fail the build."""
    t = f"read_parquet('{OUT}')"
    con.sql(f"""
        SELECT
            COUNT(*)                                    AS rows,
            COUNT(DISTINCT complaint_id)                AS distinct_ids,
            COUNT(*) FILTER (WHERE occurred_at IS NULL) AS bad_timestamps,
            MIN(occurred_at)                            AS first,
            MAX(occurred_at)                            AS last
        FROM {t}
    """).show(max_width=200)  # wide enough that no column gets hidden
    con.sql(f"""
        PIVOT (SELECT year(occurred_at) AS year, tier FROM {t})
        ON tier USING COUNT(*)
        ORDER BY year
    """).show()
    con.sql(f"""
        SELECT offense_code, ANY_VALUE(offense) AS example_label, tier, COUNT(*) AS rows
        FROM {t} GROUP BY offense_code, tier ORDER BY rows DESC
    """).show(max_rows=30)


def list_offenses() -> None:
    """Every offense code and label in the subway rows."""
    duckdb.sql(f"""
        SELECT ky_cd, ofns_desc, COUNT(*) AS rows
        FROM {RAW}
        WHERE prem_typ_desc = 'TRANSIT - NYC SUBWAY'
        GROUP BY ALL ORDER BY ky_cd
    """).show(max_rows=100)


if __name__ == "__main__":
    if "--list-offenses" in sys.argv:
        list_offenses()
    else:
        main()
