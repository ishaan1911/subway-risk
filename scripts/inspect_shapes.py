"""Check the strongest station-specific weekly patterns before publishing.

The shape model lets a station have its own pattern on 10 time blocks
(5 parts of the day, weekday or weekend). A station whose pattern is far
from its borough's (several times the usual risk in one block) is either a
real story (a terminal where people ride overnight, a nightlife stop) or an
artifact (a closure, a miscoded location, a handful of crimes on very few
entries). This prints, for the strongest patterns:

    the model's multiplier per block (station shape, vs its borough)
    with its 90% range, next to the raw data for that block: crimes and
    entries from 2022 on, and the same comparison done by hand on raw
    counts: (station's rate in the block / station's overall rate) divided
    by (borough's rate in the block / borough's overall rate). Dividing by
    the borough removes the citywide pattern (every station is riskier at
    2am), leaving only what is special about this station.

If a big multiplier rests on a few crimes, or the raw data do not show it,
look closer before trusting it.

Run (after fit_model.py chose the shape model):
    uv run scripts/inspect_shapes.py            all victim crimes
    uv run scripts/inspect_shapes.py --serious  serious tier
    uv run scripts/inspect_shapes.py --top 15
"""

import sys

import duckdb
import numpy as np

BANDS = [(0, 4), (5, 8), (9, 15), (16, 19), (20, 23)]
BAND_NAMES = ["late night 12am-4am", "morning 5am-8am", "midday 9am-3pm", "evening rush 4pm-7pm",
              "evening 8pm-11pm"]
BLOCK_NAMES = [f"weekday {b}" for b in BAND_NAMES] + [f"weekend {b}" for b in BAND_NAMES]
FROM_YEAR = 2022


def main() -> None:
    outcome = "serious" if "--serious" in sys.argv else "crimes"
    top = int(sys.argv[sys.argv.index("--top") + 1]) if "--top" in sys.argv else 10
    d = np.load(f"data/model/draws_{outcome}.npz")
    if str(d["model"]) != "shape":
        print(f"The published {outcome} model is '{d['model']}', which has no station-specific patterns. Nothing to check.")
        return
    ids = d["station_ids"].astype(str)
    shape = d["station_shape"]                       # draws x station x block (log scale)
    mean = shape.mean(axis=0)
    lo, hi = np.percentile(shape, [5, 95], axis=0)
    strength = np.abs(mean).max(axis=1)
    order = np.argsort(-strength)[:top]

    con = duckdb.connect()
    names = {r[0]: r[1:] for r in con.sql(
        "SELECT complex_id, station, routes, borough, avg_yearly_entries FROM read_parquet('data/clean/stations.parquet')"
    ).fetchall()}
    # Raw totals per station x block, same years as the published fit.
    case = " ".join(
        f"WHEN hour BETWEEN {a} AND {b} THEN {i} + CASE WHEN dow IN (0, 6) THEN 5 ELSE 0 END"
        for i, (a, b) in enumerate(BANDS))
    raw = con.sql(f"""
        SELECT complex_id, CASE {case} END AS block, SUM({outcome}) AS y, SUM(entries) AS e
        FROM read_parquet('data/clean/station_hour_year.parquet')
        WHERE year >= {FROM_YEAR} GROUP BY ALL
    """).fetchall()
    by = {(r[0], int(r[1])): (r[2], r[3]) for r in raw}
    boro_of = {sid: v[2] for sid, v in names.items()}
    boro_block: dict[tuple[str, int], list[float]] = {}
    for (sid, k), (y, e) in by.items():
        acc = boro_block.setdefault((boro_of.get(sid, "?"), k), [0.0, 0.0])
        acc[0] += y; acc[1] += e

    def boro_rel(b: str, k: int) -> float:
        y, e = boro_block.get((b, k), (0, 0))
        ty = sum(boro_block.get((b, i), (0, 0))[0] for i in range(10))
        te = sum(boro_block.get((b, i), (0, 0))[1] for i in range(10))
        return (y / e) / (ty / te) if e and ty else float("nan")

    print(f"Strongest station-specific patterns ({outcome}, data from {FROM_YEAR}). "
          f"Multiplier = this block at this station vs what its level and borough predict.\n")
    for j in order:
        sid = ids[j]
        station, routes, borough, entries = names.get(sid, ("?", "", "", 0))
        tot_y = sum(by.get((sid, k), (0, 0))[0] for k in range(10))
        tot_e = sum(by.get((sid, k), (0, 0))[1] for k in range(10))
        print(f"{station} ({routes}), {borough}, complex {sid}: about {entries:,.0f} entries a year, "
              f"{tot_y:,.0f} crimes since {FROM_YEAR}")
        print(f"  {'block':32s} {'model x':>8s} {'90% range':>14s} {'crimes':>8s} {'entries':>13s} {'raw, same idea':>15s}")
        for k in np.argsort(-np.abs(mean[j]))[:4]:
            y, e = by.get((sid, int(k)), (0, 0))
            rel = (y / e) / (tot_y / tot_e) / boro_rel(borough, int(k)) if e and tot_y else float("nan")
            print(f"  {BLOCK_NAMES[k]:32s} {np.exp(mean[j, k]):8.2f} {np.exp(lo[j, k]):6.2f} to {np.exp(hi[j, k]):5.2f} "
                  f"{y:8.1f} {e:13,.0f} {rel:15.2f}")
        print()
    print("Read 'raw, same idea' as a check: it should point the same way as the model, and a big model")
    print("multiplier should rest on more than a handful of crimes. The model's number is pulled toward 1")
    print("(partial pooling), so it is usually smaller than the raw ratio.")


if __name__ == "__main__":
    main()
