"""Assign every crime to an MTA station complex.

What inspection taught us (see CLAUDE.md, known data quirks):
- NYPD coordinates are usually the station, but about 130 points are
  shared defaults: transit district offices or placeholders used for many
  different stations (one Manhattan point carries 19 station names).
- NYPD names are ambiguous ("125 STREET" is four stations, "86 STREET" is
  seven) and often old ("PACIFIC STREET", "BROADWAY-EAST NEW YORK").
- Neither signal works alone, so we combine them in two passes.

Pass 1, trustworthy coordinates (most crimes):
  a. A hand-checked override wins, if one exists.
  b. If the nearest station is very close and its name partly matches,
     take it ("JAY STREET-BOROUGH HALL" stays at Jay St, not Borough Hall).
  c. Otherwise take the best name match nearby; ties go to the nearest.
  d. Otherwise, if the name clearly identifies one complex anywhere in the
     city, take it: the coordinates are probably off ("ROOSEVELT ISLAND"
     crimes placed next to Astoria Blvd).
  e. Otherwise, if a station is close, take it (old names like
     "PACIFIC STREET" sit right on the station that replaced them).
  f. Otherwise leave it for pass 2.

Pass 2, default coordinates (and anything pass 1 could not place):
  Learn from pass 1. Each pass-1 match is a vote: this NYPD name, in this
  transit district, means this complex. Use the votes for the same name and
  district, then the same name anywhere, and share each crime across the
  voted complexes in proportion to the votes (a "145 STREET" crime counts
  0.69 at 145 St (1), 0.21 at 145 St (A C B D) and so on). Otherwise use a
  name that matches exactly one complex in the city. If none of that
  works, the crime is "unresolved": it still counts in system-wide totals,
  but it is not assigned to any station. A guess would be worse than no
  answer.

The MTA list has one row per station complex, with one coordinate point
and every name the complex has gone by. Only complexes that exist in the
ridership data are candidates (this also drops Staten Island Railway
stations, which are not in our scope).

Work happens per distinct (name, district, coordinates) combination, not
per crime, because crimes at the same place share all three.

Run:
    uv run scripts/match_stations.py
"""

import csv
import json
import math
import os
import re
import ssl
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import certifi
import duckdb

SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
APP_TOKEN = os.environ.get("SOCRATA_APP_TOKEN")

STATIONS_URL = "https://data.ny.gov/resource/5f5g-n3cz.json"
STATIONS_RAW = Path("data/raw/stations/stations.json")
OVERRIDES = Path("config/station_overrides.csv")
INCIDENTS = Path("data/clean/incidents.parquet")
RIDERSHIP = "data/raw/ridership/*/*.parquet"
OUT = Path("data/clean/incidents_matched.parquet")
MAPPING_OUT = Path("data/clean/station_mapping.parquet")

REQUIRED = {"complex_id", "stop_name", "latitude", "longitude"}

# Thresholds. Each one is a judgment call; the checks print enough to see
# whether it is set sensibly.
NEARBY_M = 1000        # pass 1 only looks this far for a name match
CLOSE_M = 200          # "very close" for rule 1b (complex coordinates are one point per complex)
CLOSE_NAME = 0.5       # partial name match needed for rule 1b
GOOD_NAME = 0.6        # name match needed for rule 1c
DISTANCE_ONLY_M = 300  # rule 1d: a station this close is trusted without a name
DEFAULT_POINT_KM = 0.5 # a point farther than this from every station is a default
MAX_UNRESOLVED = 0.15  # stop the build if more crimes than this cannot be placed


# ---------- Station list ----------

def fetch_stations() -> None:
    if STATIONS_RAW.exists():
        return
    request = urllib.request.Request(f"{STATIONS_URL}?{urllib.parse.urlencode({'$limit': 5000})}")
    if APP_TOKEN:
        request.add_header("X-App-Token", APP_TOKEN)
    with urllib.request.urlopen(request, timeout=120, context=SSL_CONTEXT) as resp:
        rows = json.loads(resp.read())
    if not rows:
        raise RuntimeError("station list came back empty")
    missing = REQUIRED - set(rows[0])
    if missing:
        raise RuntimeError(f"station list is missing {missing}. Found: {sorted(rows[0])}")
    STATIONS_RAW.parent.mkdir(parents=True, exist_ok=True)
    STATIONS_RAW.write_text(json.dumps(rows))
    print(f"downloaded {len(rows)} stations")


def load_stations(con: duckdb.DuckDBPyConnection) -> list[dict]:
    """Physical stations, restricted to complexes that have ridership."""
    with_riders = {
        r[0] for r in con.sql(
            f"SELECT DISTINCT station_complex_id FROM read_parquet('{RIDERSHIP}')"
        ).fetchall()
    }
    stations, skipped = [], []
    for r in json.loads(STATIONS_RAW.read_text()):
        # Socrata's JSON leaves a key out entirely when its value is empty,
        # so a field can be missing on some rows even if the first row has it.
        complex_id = r.get("complex_id")
        if complex_id is None or str(complex_id) not in with_riders:
            continue
        if not r.get("latitude") or not r.get("longitude"):
            skipped.append(f"{r.get('stop_name')} (complex {complex_id})")
            continue
        # A complex can be known by several names: its own, a display name,
        # and the names of the stations it joined ("45 Rd-Court House Sq"
        # became part of Court Sq-23 St). Any of them can match NYPD's name.
        names = [r.get("stop_name"), r.get("display_name")]
        names += re.split(r"[;|]", r.get("constituent_station_names") or "")
        variants = [t for t in (tokens(n) for n in names if n) if t]
        stations.append({
            "complex_id": str(complex_id),
            "stop_name": r.get("stop_name", ""),
            "routes": r.get("daytime_routes", ""),
            "lat": float(r["latitude"]),
            "lon": float(r["longitude"]),
            "variants": variants,
        })
    if skipped:
        print(f"skipped {len(skipped)} station rows with no coordinates: {skipped[:10]}"
              f"{' ...' if len(skipped) > 10 else ''}")
    if not stations:
        first = json.loads(STATIONS_RAW.read_text())[0]
        raise RuntimeError(
            f"No usable stations. Columns in {STATIONS_RAW}: {sorted(first)}. "
            f"Expected {sorted(REQUIRED)}. Delete the file to re-download it."
        )
    return stations


# ---------- Names and distances ----------

# Map spelling variants to one form so "STREET", "ST." and "St" compare equal.
ABBREVIATIONS = {
    "STREET": "ST", "AVENUE": "AV", "AVE": "AV", "BOULEVARD": "BLVD",
    "PARKWAY": "PKWY", "ROAD": "RD", "PLACE": "PL", "SQUARE": "SQ",
    "HEIGHTS": "HTS", "CENTER": "CTR", "JUNCTION": "JCT", "TERM": "TERMINAL",
    "TERMI": "TERMINAL", "HIGHWAY": "HWY", "EAST": "E", "WEST": "W",
    "NORTH": "N", "SOUTH": "S", "BEACH": "BCH",
    "STATION": "", "AND": "", "THE": "",
}


def tokens(name: str | None) -> set[str]:
    if not name or name == "(null)":
        return set()
    out = set()
    for w in re.split(r"[^A-Z0-9]+", name.upper()):
        w = re.sub(r"^(\d+)(ST|ND|RD|TH)$", r"\1", w)  # 1ST -> 1, 42ND -> 42
        w = ABBREVIATIONS.get(w, w)
        if w:
            out.add(w)
    return out


def name_score(nypd: set[str], mta: set[str]) -> float:
    """Share of the NYPD name's words found in the MTA name (0 to 1).
    Numbers identify stations ("59" vs "50"), so a number mismatch is penalized."""
    if not nypd:
        return 0.0
    score = len(nypd & mta) / len(nypd)
    numbers = {t for t in nypd if t.isdigit()}
    if numbers and not (numbers & mta):
        score *= 0.3
    return score


def station_score(name_tokens: set[str], station: dict) -> float:
    """Best match between an NYPD name and any of a complex's names."""
    return max((name_score(name_tokens, v) for v in station["variants"]), default=0.0)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine: great-circle distance between two points on Earth, in meters."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(a))


def nearest_per_complex(lat: float, lon: float, stations: list[dict], within_m: float) -> list[tuple]:
    """(complex_id, distance, station) for the closest station of each complex in range."""
    best: dict[str, tuple] = {}
    for s in stations:
        d = distance_m(lat, lon, s["lat"], s["lon"])
        if d <= within_m and (s["complex_id"] not in best or d < best[s["complex_id"]][1]):
            best[s["complex_id"]] = (s["complex_id"], d, s)
    return sorted(best.values(), key=lambda x: x[1])


def citywide_name_matches(name_tokens: set[str], stations: list[dict]) -> tuple[float, set[str]]:
    """Best name score anywhere in the city, and every complex that reaches it."""
    best, complexes = 0.0, set()
    for s in stations:
        sc = station_score(name_tokens, s)
        if sc > best:
            best, complexes = sc, {s["complex_id"]}
        elif sc == best and sc > 0:
            complexes.add(s["complex_id"])
    return best, complexes


# ---------- Matching ----------

def load_overrides() -> dict[str, str]:
    if not OVERRIDES.exists():
        OVERRIDES.parent.mkdir(parents=True, exist_ok=True)
        OVERRIDES.write_text("nypd_station_name,complex_id,reason\n")
        return {}
    with OVERRIDES.open() as f:
        return {r["nypd_station_name"]: r["complex_id"].strip() for r in csv.DictReader(f)}


def find_default_points(groups: list[dict], stations: list[dict], city_names: dict) -> set[tuple]:
    """Coordinates that are not a real station location.
    Either far from every station, or shared by names that clearly belong
    to two or more different complexes (an office or placeholder point)."""
    names_at: dict[tuple, set[str]] = defaultdict(set)
    for g in groups:
        names_at[(g["lat"], g["lon"])].add(g["name"])
    defaults = set()
    for point, names in names_at.items():
        lat, lon = point
        if not nearest_per_complex(lat, lon, stations, DEFAULT_POINT_KM * 1000):
            defaults.add(point)
            continue
        if any("DISTRICT" in n and "OFFICE" in n for n in names):
            defaults.add(point)
            continue
        named_complexes = set()
        for n in names:
            score, complexes = city_names[n]
            if score >= GOOD_NAME and len(complexes) == 1:
                named_complexes |= complexes
        if len(names) >= 3 and len(named_complexes) >= 2:
            defaults.add(point)
    return defaults


def pass_one(g: dict, stations: list[dict], city_names: dict, by_complex: dict) -> dict | None:
    candidates = nearest_per_complex(g["lat"], g["lon"], stations, NEARBY_M)
    if not candidates:
        return None
    name_tokens = tokens(g["name"])
    scored = [(cid, d, s, station_score(name_tokens, s)) for cid, d, s in candidates]

    cid, d, s, sc = scored[0]  # nearest complex
    if d <= CLOSE_M and sc >= CLOSE_NAME:
        return result(s, d, sc, "close_and_named")

    best = max(x[3] for x in scored)
    if best >= GOOD_NAME:
        cid, d, s, sc = min((x for x in scored if x[3] == best), key=lambda x: x[1])
        return result(s, d, sc, "name_nearby")

    # A name that clearly identifies one complex anywhere in the city beats a
    # nearby station with no name match: the coordinates are probably off
    # ("ROOSEVELT ISLAND" crimes placed next to Astoria Blvd).
    city_score, city_complexes = city_names[g["name"]]
    if city_score >= GOOD_NAME and len(city_complexes) == 1:
        s = by_complex[next(iter(city_complexes))]
        return result(s, distance_m(g["lat"], g["lon"], s["lat"], s["lon"]), city_score, "unique_name_far")

    cid, d, s, sc = scored[0]
    if d <= DISTANCE_ONLY_M:
        return result(s, d, sc, "distance_only")
    return None


def pass_two(g: dict, votes_nd: dict, votes_n: dict, city_names: dict, by_complex: dict) -> dict:
    """Crimes at default points. The votes from pass 1 say how this NYPD name
    (in this transit district) splits across complexes, and each crime is
    shared out in those proportions. Giving everything to the majority
    complex inflated it and made its siblings look unrealistically safe
    (145 St (1) took all of 140 such crimes while 145 St (A C B D) got none)."""
    counter = votes_nd.get((g["name"], g["district"]))
    method = "learned_name_district"
    if not counter:
        counter = votes_n.get(g["name"])
        method = "learned_name"
    if counter:
        total = sum(counter.values())
        shares = [(cid, n / total) for cid, n in counter.most_common()]
    else:
        score, complexes = city_names[g["name"]]
        if score >= GOOD_NAME and len(complexes) == 1:
            shares, method = [(next(iter(complexes)), 1.0)], "unique_name"
        else:
            shares, method = [(None, 1.0)], "unresolved"
    # The NYPD point is not the real location here, so no distance is reported.
    return {"shares": shares, "distance_m": None, "name_score": None, "method": method}


def result(s: dict, d: float, sc: float | None, method: str) -> dict:
    return {"shares": [(s["complex_id"], 1.0)], "distance_m": round(d, 1),
            "name_score": None if sc is None else round(sc, 2), "method": method}


def main() -> None:
    fetch_stations()
    con = duckdb.connect()
    stations = load_stations(con)
    by_complex = {}
    for s in stations:
        by_complex.setdefault(s["complex_id"], s)
    overrides = load_overrides()
    unknown = {cid for cid in overrides.values() if cid not in by_complex}
    if unknown:
        raise RuntimeError(f"overrides name complexes with no ridership or unknown ids: {unknown}")

    groups = [
        {"name": n, "district": d, "lat": la, "lon": lo, "crimes": c}
        for n, d, la, lo, c in con.sql(f"""
            SELECT coalesce(nypd_station_name, '(null)'), coalesce(transit_district, '(null)'),
                   lat::DOUBLE, lon::DOUBLE, COUNT(*)
            FROM read_parquet('{INCIDENTS}') GROUP BY ALL
        """).fetchall()
    ]
    print(f"{len(groups):,} distinct (name, district, coordinates) combinations, "
          f"{len(by_complex)} candidate complexes")

    city_names = {}
    for g in groups:
        if g["name"] not in city_names:
            city_names[g["name"]] = citywide_name_matches(tokens(g["name"]), stations)
    defaults = find_default_points(groups, stations, city_names)
    print(f"{len(defaults)} coordinate points treated as defaults (not real station locations)")

    votes_nd: dict[tuple, Counter] = defaultdict(Counter)
    votes_n: dict[str, Counter] = defaultdict(Counter)
    pending = []
    for g in groups:
        g["default_point"] = (g["lat"], g["lon"]) in defaults
        if g["name"] in overrides:
            s = by_complex[overrides[g["name"]]]
            d = None if g["default_point"] else distance_m(g["lat"], g["lon"], s["lat"], s["lon"])
            g.update(result(s, d or 0, None, "override"))
            if g["default_point"]:
                g["distance_m"] = None
            votes_nd[(g["name"], g["district"])][overrides[g["name"]]] += g["crimes"]
            votes_n[g["name"]][overrides[g["name"]]] += g["crimes"]
            continue
        m = None if g["default_point"] else pass_one(g, stations, city_names, by_complex)
        if m is None:
            pending.append(g)
            continue
        g.update(m)
        cid = m["shares"][0][0]
        votes_nd[(g["name"], g["district"])][cid] += g["crimes"]
        votes_n[g["name"]][cid] += g["crimes"]

    for g in pending:
        g.update(pass_two(g, votes_nd, votes_n, city_names, by_complex))

    # Fail loudly instead of writing a useless result.
    total = sum(g["crimes"] for g in groups)
    unresolved = sum(g["crimes"] for g in groups if g["method"] == "unresolved")
    if unresolved / total > MAX_UNRESOLVED:
        raise RuntimeError(
            f"{unresolved:,} of {total:,} crimes ({unresolved / total:.0%}) unresolved, "
            f"above the {MAX_UNRESOLVED:.0%} limit. Something upstream is wrong; nothing was written."
        )

    MAPPING_OUT.parent.mkdir(parents=True, exist_ok=True)
    # One row per (location, complex) with the share of each crime that goes
    # there. Most locations have a single complex with weight 1.
    rows = []
    for g in groups:
        for cid, weight in g["shares"]:
            st = by_complex.get(cid) if cid else None
            rows.append({
                "name": g["name"], "district": g["district"], "lat": g["lat"], "lon": g["lon"],
                "crimes": g["crimes"], "default_point": g["default_point"], "complex_id": cid,
                "mta_stop_name": st["stop_name"] if st else None, "mta_routes": st["routes"] if st else None,
                "weight": weight, "distance_m": g["distance_m"], "name_score": g["name_score"],
                "method": g["method"],
            })
    tmp = MAPPING_OUT.with_suffix(".json")
    tmp.write_text(json.dumps(rows))
    con.sql(f"""
        COPY (SELECT * FROM read_json('{tmp}', columns = {{
            name: 'VARCHAR', district: 'VARCHAR', lat: 'DOUBLE', lon: 'DOUBLE', crimes: 'BIGINT',
            default_point: 'BOOLEAN', complex_id: 'VARCHAR', mta_stop_name: 'VARCHAR',
            mta_routes: 'VARCHAR', weight: 'DOUBLE', distance_m: 'DOUBLE', name_score: 'DOUBLE',
            method: 'VARCHAR'
        }})) TO '{MAPPING_OUT}' (FORMAT parquet)
    """)
    tmp.unlink()

    con.sql(f"""
        COPY (
            SELECT i.*, m.complex_id, m.mta_stop_name, m.mta_routes, m.weight, m.distance_m,
                   m.name_score, m.method AS match_method, m.default_point
            FROM read_parquet('{INCIDENTS}') i
            JOIN read_parquet('{MAPPING_OUT}') m
              ON m.name = coalesce(i.nypd_station_name, '(null)')
             AND m.district = coalesce(i.transit_district, '(null)')
             AND m.lat = i.lat::DOUBLE AND m.lon = i.lon::DOUBLE
        ) TO '{OUT}' (FORMAT parquet)
    """)
    print(f"wrote {OUT} and {MAPPING_OUT}")
    checks(con)


# ---------- Checks ----------

def checks(con: duckdb.DuckDBPyConnection) -> None:
    t = f"read_parquet('{OUT}')"

    def show(title: str, query: str, rows: int = 20) -> None:
        print(f"\n=== {title} ===")
        con.sql(query).show(max_rows=rows, max_width=220)

    # A crime can be shared across complexes, so counts are sums of weights.
    show("Every crime kept exactly once? (weights per crime must add up to 1)", f"""
        WITH per_crime AS (SELECT complaint_id, SUM(weight) AS w FROM {t} GROUP BY 1)
        SELECT (SELECT COUNT(*) FROM read_parquet('{INCIDENTS}')) AS incidents_in,
               COUNT(*) AS distinct_ids,
               COUNT(*) FILTER (WHERE abs(w - 1) > 1e-9) AS weights_not_one,
               (SELECT COUNT(*) FROM {t}) AS rows_out
        FROM per_crime
    """)

    show("How was each crime matched?", f"""
        SELECT match_method, default_point, ROUND(SUM(weight)) AS crimes,
               ROUND(100.0 * SUM(weight) / SUM(SUM(weight)) OVER (), 1) AS pct,
               ROUND(quantile_cont(distance_m, 0.5)) AS median_m,
               ROUND(quantile_cont(distance_m, 0.9)) AS p90_m
        FROM {t} GROUP BY ALL ORDER BY crimes DESC
    """)

    show("Generic names now shared across siblings (2022 to 2024)", f"""
        SELECT nypd_station_name, mta_stop_name, mta_routes, ROUND(SUM(weight), 1) AS crimes
        FROM {t}
        WHERE nypd_station_name IN ('145 STREET', 'CANAL STREET', '50 STREET', '86 STREET')
          AND year(occurred_at) BETWEEN 2022 AND 2024
        GROUP BY ALL ORDER BY nypd_station_name, crimes DESC
    """, rows=30)

    show("Known hard cases", f"""
        SELECT nypd_station_name, mta_stop_name, mta_routes, match_method, ROUND(SUM(weight), 1) AS crimes
        FROM {t}
        WHERE nypd_station_name IN (
            '59 ST.-COLUMBUS CIRCLE', 'JAY STREET-BOROUGH HALL', '45 ROAD-COURT HOUSE SQUARE',
            '149 ST.-GRAND CONCOURSE', 'VAN WYCK BLVD.-BRIARWOOD', '179 ST.-JAMAICA',
            'PACIFIC STREET', 'PELHAM BAY PARK')
        GROUP BY ALL ORDER BY nypd_station_name, crimes DESC
    """, rows=40)

    show("REVIEW: unresolved, by NYPD name (counted citywide, not at any station)", f"""
        SELECT nypd_station_name, transit_district, COUNT(*) AS crimes
        FROM {t} WHERE match_method = 'unresolved'
        GROUP BY ALL ORDER BY crimes DESC
    """, rows=20)


if __name__ == "__main__":
    main()
