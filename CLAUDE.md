# Subway risk per ride (NYC)

## Purpose
Estimate how risky a NYC subway ride is, per ride, for each station and hour of
the week, using public NYPD and MTA data. The core question:

> Once you account for how many people ride, does a rider's risk really depend
> on when and where they ride, and does the past predict the next year?

Either answer is a valid result. If patterns hold, the tool shows when and where
to be more alert. If they mostly do not, that is the finding, reported honestly.

Audience: riders, and senior engineers or hiring managers reading the write-up.
Every decision should be explainable in one or two sentences.

## How to work with me (Ishaan)
I am building this to learn DuckDB, Bayesian modeling, and the frontend stack.
- Before introducing a new concept or tool, ask what I already know about it.
- Explain the why behind each step briefly. Prefer reasoning over recipes.
- Guide me to write code when I ask to learn; write it for me when I ask for it.
  When you write code, walk me through the important lines.
- When something fails, help me read the error (bottom of the traceback first)
  before giving the fix.
- Test or at least syntax-check code before handing it over.
- Flag data surprises immediately; never quietly work around them.
- Never use em dashes or en dashes in anything you write (code comments, docs,
  messages). Use commas, colons, or separate sentences.

## Stack (decided; do not change without asking)
| Layer | Choice | Why |
|---|---|---|
| Environment | uv | Fast installs, lockfile, same env locally and in CI |
| Pipeline | DuckDB + Parquet | Analytical (OLAP) work, no server, queries files directly, same engine runs in the browser |
| Data checks | Pandera | Bad data fails the build instead of shipping wrong risk numbers |
| Model | PyMC + nutpie, ArviZ | Hierarchical Poisson with ridership exposure, uncertainty ranges, fast sampling |
| Frontend | Vite + TypeScript | Thin, so effort goes to the model |
| In-browser data | DuckDB-WASM | SQL in the browser against static Parquet, no backend |
| Map | MapLibre + Protomaps PMTiles, deck.gl | Self-hosted basemap, no API keys or usage limits |
| Charts | Observable Plot | Heatmaps and backtest charts |
| Build and deploy | GitHub Actions to GitHub Pages | Weekly rebuild, $0 hosting |

Deliberately not used: a backend server, Postgres/MySQL, dbt/SQLMesh, LLM
features, Docker. Reason: the data is public and changes weekly, so a static
site is faster, cheaper, and has fewer failure points.

## Repository layout
```
scripts/                 pipeline steps, run in order
  fetch_complaints.py    NYPD subway complaints to data/raw/complaints/<year>/
  inspect_complaints.py  first look at raw complaints (read only)
  inspect_round2.py      follow-up inspection (read only)
  clean_complaints.py    raw to data/clean/incidents.parquet
  fetch_ridership.py     MTA entries per station per hour, weekly requests, to
                         data/raw/ridership/<year>/<week>.parquet; --verify, --coverage
  match_stations.py      crimes to station complexes (two passes, shared weights)
  build_rates.py         station x year x day x hour table, stations.parquet with flags
  fit_model.py           Bayesian model plus backtest (--serious for the serious tier)
  explore_results.py     read station results with caveats (internal)
  check_suspects.py      diagnostics for suspicious station results (internal)
  validate.py            Pandera and cross-table checks per stage; exit 1 on failure
  run_pipeline.py        runs every step in order with checks between (--no-fetch)
config/station_overrides.csv   hand-checked NYPD name to complex fixes, with reasons
data/                    gitignored; rebuilt by running the scripts
  raw/                   downloads exactly as received; never edited
  clean/                 outputs of cleaning steps (Parquet)
docs/decisions/          one short note per major decision
```
Run any step with `uv run scripts/<name>.py`, or everything with
`uv run scripts/run_pipeline.py --no-fetch`. New pipeline steps follow the
same pattern: read from raw or clean, write Parquet to clean, print checks,
and add their rules to validate.py so the pipeline stops on bad output.

## Data sources
| Data | Portal | Dataset id | Notes |
|---|---|---|---|
| NYPD Complaint Data Historic | data.cityofnewyork.us | qgea-i56i | Past full years |
| NYPD Complaint Data Current YTD | data.cityofnewyork.us | 5uac-w243 | Current year, lags a few months |
| MTA Subway Hourly Ridership 2017 to 2019 | data.ny.gov | t69i-h2me | |
| MTA Subway Hourly Ridership 2020 to 2024 | data.ny.gov | wujg-7c2s | |
| MTA Subway Hourly Ridership 2025 onward | data.ny.gov | 5wq4-mkjj | |
| MTA Subway Stations and Complexes | data.ny.gov | 5f5g-n3cz | One row per complex (445): complex_id, stop_name, display_name, constituent_station_names, latitude, longitude |

Per-ride analysis covers 2017 onward because hourly ridership starts in 2017.
Crime counts alone can go back further for the history view.

## Known data quirks (verified by inspection; do not rediscover)
- NYPD writes missing values as the literal text `(null)`, not SQL NULL.
  `IS NOT NULL` alone does not filter them. Always check both.
- Text offense labels are inconsistent and sometimes truncated at 30
  characters. Code 343 appears as three labels. Always filter on the numeric
  offense code `ky_cd`, never on `ofns_desc`. One label can map to two codes
  (felony vs misdemeanor), for example SEX CRIMES is 116 and 233.
- `cmplnt_fr_dt` has a time part that is always zero; the real time is in
  `cmplnt_fr_tm`. Build timestamps as DATE + TIME.
- Times are rounded by reporters: about 12.6% are exactly on the hour (vs 1.7%
  expected). Hourly bins are fine; neighboring hours should share information
  in the model. Exact midnight is not a default value (only 0.35% of rows).
- NYPD `station_name` merges different stations (for example "125 STREET" is
  four separate stations on different lines). Never match stations by name.
  Match by latitude and longitude to the nearest MTA station.
- Coordinates appear to point at the station rather than the exact spot, but
  about 130 points are shared defaults (transit district offices and
  placeholders), each carrying many unrelated station names. One Manhattan
  point carries 19 names; four Jamaica F stations share one point 2.4 km
  away. Coordinates alone matched Columbus Circle crimes to 50 St.
- NYPD names are often outdated (PACIFIC STREET, BROADWAY-EAST NEW YORK,
  LAWRENCE STREET, JAY STREET-BOROUGH HALL) or generic (86 STREET is seven
  stations). Names alone are not enough either.
- Station matching (scripts/match_stations.py) therefore uses two passes:
  trusted coordinates plus names first, then votes learned from those
  matches (same name and transit district) for crimes at default points.
  Unclear cases are left unresolved rather than guessed. Hand-checked
  exceptions live in config/station_overrides.csv, each with a reason.
- Murder (ky_cd 101) does not appear in subway premise rows at all. Homicides
  are effectively missing from this data. State this as a limitation.
- Fare evasion (343) was near zero through 2023, then about 11,000 to 14,000 a
  year from 2024. Enforcement offenses rose about 11 times from 2019 to 2025
  while victim crimes fell about 9% in raw counts. Raw complaint totals
  measure policing, not rider risk.
- Socrata API: page with a stable `$order` (`:id` for raw rows), page size
  50,000 max, retry timeouts, aggregate on the server (`$select ... $group`).
  A query that matches nothing returns status 200 with only a header: always
  treat empty results as an error or warning, never as success.
- MTA hourly ridership: about 1 million raw rows per month (one per station,
  hour and payment type). A month per request times out; a week per request
  works. Group by the raw `transit_timestamp` on the server and compute day of
  week and hour locally. `transit_mode` values: `subway`,
  `staten_island_railway`, `tram`.
- Hourly ridership starts on 2017-01-13, not 2017-01-01. The fetch script
  looks this up from the API.
- macOS python.org Python lacks CA certificates. Use certifi for SSL contexts.
- Socrata JSON omits a key entirely when its value is empty, so checking the
  first row does not prove every row has a field. Read fields with .get().
- Checks must test whether a result is useful, not only that row counts
  match. match_stations.py stops if no stations load or more than 15% of
  crimes are unresolved.
- Recent DuckDB: relations have no `.fetchone()`. Use `.fetchall()[0][0]`.
  `QUALIFY` cannot be combined with `GROUP BY ALL`; list group columns.

## Core decisions (locked)
1. Outcome = victim crimes only, filtered by `ky_cd`, subway premise only
   (`prem_typ_desc = 'TRANSIT - NYC SUBWAY'`).
   - Serious tier: 101 murder, 103 negligent homicide, 104 rape, 105 robbery,
     106 felony assault, 116 felony sex crimes, 124 kidnapping.
   - Other victim tier: 109 grand larceny, 230 jostling, 233 misdemeanor sex
     crimes, 238 fraudulent accosting, 341 petit larceny, 344 assault 3,
     355 offenses against the person, 578 harassment 2.
   - Excluded: enforcement-driven offenses (343 fare evasion, drugs, weapons
     possession, admin code, public administration, trespass), property damage
     (criminal mischief, arson), fraud, forgery, burglary, stolen property.
2. Exposure = MTA entries per station per hour of week per year. Risk is
   reported as incidents per million entries.
3. Station matching combines coordinates and names (see quirks above), never
   either alone. Unresolved crimes count in citywide totals but are not
   assigned to any station. Only complexes with ridership are candidates.
   Crimes at default points are shared across complexes in proportion to
   the learned votes (column weight in incidents_matched; every crime's
   weights add to 1, so crime counts are sums of weights and can be
   fractional). Giving all of them to the majority sibling had made
   145 St (1) look extreme and 145 St (A C B D) and Canal St (A C E)
   unrealistically safe.
8. Every station carries two reliability flags (data/clean/stations.parquet):
   pct_from_default_points (share of its crimes placed by votes rather than
   its own coordinates) and avg_yearly_entries (very low entries, as at
   Broad Channel, a transfer point, make per-entry rates overstate risk for
   people passing through). The website must show these, not hide them.
4. Crime and ridership always use the same time window. The ridership cutoff is
   read from the latest date in data/clean/incidents.parquet, and the join step
   starts both at the first ridership day (2017-01-13), dropping earlier crimes.
5. Explicit column lists only. Victim and suspect demographics (race, age, sex)
   are never kept. Reason: they do not answer "how risky is my ride", and a
   public crime map with race enables profiling.
6. Never label or rank stations as "dangerous". Show rates with uncertainty
   ranges and frame output as "when and where to be more alert". Station crime
   largely tracks neighborhood crime, so rankings would stigmatize areas.
7. Raw files are never edited. Each fetch stores the query that produced it and
   re-downloads automatically if the query changes.

## Model plan
- Hierarchical Poisson: incidents ~ Poisson(entries x rate), with log rate built
  from a station effect (partially pooled), an hour-of-week effect smoothed
  across neighboring hours, and a year trend.
- Decide explicitly how to treat 2020 and 2021 (pandemic ridership collapse;
  serious crime barely fell while riders did).
- Version 1 (scripts/fit_model.py): train on 2022 to 2024 (post-pandemic
  riding patterns), test on 2025. Earlier years can be added later as a
  comparison. Posterior draws are saved as NumPy .npz in data/model/.
- Every method in the backtest is scaled to the test year's citywide total,
  so the test measures where and when, not how much overall.
- The model was checked on synthetic data with known station effects before
  real use (it recovered them: correlation 0.96, calibration 92%).
- Validation: train on past years, test on the next year.
  Compare against a baseline (historical average rate per station and hour).
  Report held-out log likelihood and calibration of 90% intervals.
  If the model barely beats the baseline, say so.

## Verified baselines (as of the December 2026 data pull)
- data/clean/incidents.parquet: 59,716 rows, 59,716 distinct ids, 0 bad
  timestamps, 2017-01-01 to 2026-09-30, serious tier 10,185.
- Victim crimes per year: about 6,000 to 7,000 in normal years, lower in 2020
  and 2021.
- data/raw/ridership: 514 weekly files (--verify), no missing days except
  before 2017-01-13 (--coverage), 34,871,263 station-hours, 426 station
  complexes, 2017-01-13 00:00 to 2026-09-30 23:00, about 12.1 billion entries.
- The full grid would be 426 x 24 x 3,548 days = about 36.3 million
  station-hours, so about 4% of station-hours are absent (likely zero-entry
  hours, the 2020 to 2021 overnight closures, and stations closed or not yet
  open). Absent means zero entries, not missing data; handle in the join.
- data/clean/incidents_matched.parquet (with shared weights): 59,716 crimes,
  64,175 rows, every crime's weights add to 1. 148 unresolved (mostly
  district offices). 129 default coordinate points. Placed crimes in the
  rates window: 59,393. 86 STREET splits across six 86 St complexes.
- Model v1 (crimes, train 2022 to 2024, test 2025, 4 chains x 1000 draws,
  about 110 minutes on Ishaan's Mac): max r_hat 1.006, min ess_bulk 984,
  0 divergences. Backtest log likelihood vs hour only: model +884,
  raw station x hour -8,721. Station 2025 totals inside 90% ranges: 90% of
  424 stations. Typical station factor 1.88 (90% range 1.80 to 1.96) after
  hour of week. Hour of day relative to average hour: 02:00 about 11.6,
  08:00 about 0.45.
- Model v2 (same model; sufficient statistics, centered parameters, direct
  random-walk prior): 21 seconds instead of 6,647, 15 gradient evaluations
  per draw instead of up to 1,023. Same results: +884.3, calibration 89%,
  station factor 1.87, min ess_bulk 3,622, max r_hat 1.006.
- Current baseline (v2 with shared weights), all victim crimes: +839.1 vs
  hour only, calibration 89%, station factor 1.85; 126 stations clearly
  above, 123 clearly below, 176 indistinguishable. Serious: +181.8,
  calibration 94%, station factor 2.21. Sampling about 15 seconds each.
- Known residual issues: some busy Manhattan stations look implausibly
  safe (Canal St A C E: about 2 crimes in three years on 4.1 million
  entries a year; Cathedral Pkwy C B), most likely because NYPD rarely
  places crimes at them, not because they are safe. Low-entry stations
  (Broad Channel, Rockaway A stops) look riskier per entry than they are.
If a rebuild differs a lot from these, investigate before moving on.

## Known limitations (must appear in the write-up)
- Only reported crimes are included; underreporting varies by offense.
- Ridership counts paid entries only: transfers and fare evaders are missing,
  so stations with heavy fare evasion look riskier per ride than they are.
- Homicides are absent from the subway premise data.
- Current-year data lags by a few months.
- Hour of occurrence is approximate (reporter rounding).

## Status
Update this line as steps finish.
Done: fetch, inspect, clean complaints; fetch and verify ridership; station
matching; join into per-station, per-hour-of-week rates; model v1 with
backtest; model v2 (fast); serious-tier model; first exploration, which
found the winner-takes-all matching artifact (now fixed by shared weights).
Pandera checks and run_pipeline.py done. Next: frontend (static site), then
GitHub Actions, then write-up and decision notes.
