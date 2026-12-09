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
  fit_model.py           fits two candidate models, backtests both on a held-out year,
                         refits the winner on 2022 to latest (--serious for the serious tier)
  inspect_shapes.py      strongest station-specific patterns vs the raw data; run and
                         read before publishing whenever the shape model is chosen
  explore_results.py     read station results with caveats (internal)
  check_suspects.py      diagnostics for suspicious station results (internal)
  validate.py            Pandera and cross-table checks per stage; exit 1 on failure
  run_pipeline.py        runs every step in order with checks between (--no-fetch)
  export_site_data.py    small Arrow files and summary.json for the site, in site/public/data/
site/                    Vite + TypeScript static site (npm run dev / npm run build)
  src/db.ts              DuckDB-WASM setup: loads data/*.arrow into in-browser tables
  src/data.ts            every query the site runs, plus summary.json types
  src/state.ts           one shared state (day, hour, tier, open station, trip); views subscribe
  src/router.ts          hash routes: #/ map, #/station/<id>, #/plan/<from>/<to>, #/about
  src/map.ts             3D map: deck.gl columns on MapLibre, trip arc, tooltip, camera moves
  src/panel.ts           left panel: nav, station search, tier, day, hour, play, flat view
  src/charts.ts          Observable Plot charts (week heatmap, day chart, trip chart, About charts)
  src/format.ts          labels: "1 in N entries", "Friday 1am (Thursday night)", chips
  src/views/station.ts   station page (drawer), incl. "What stands out here" from station_blocks
  src/views/plan.ts      trip planner (drawer)
  src/views/about.ts     "How we know" page
.github/workflows/rebuild.yml  weekly rebuild and deploy (see Deployment below)
scripts/setup_basemap.sh extracts the NYC basemap (site/public/data/nyc.pmtiles) from
                         the latest Protomaps daily build; needs `brew install pmtiles`
config/station_overrides.csv   hand-checked NYPD name to complex fixes, with reasons
config/subway_murders.csv      NYPD transit murder counts by year, each with a source URL
                               (context only; update by hand when new figures are published)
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
  are effectively missing from this data. Even if present they could not be
  modeled: about 3 to 10 a year against more than a billion entries, spread
  over 426 stations x 168 hours. The site shows yearly counts from
  config/subway_murders.csv as context on the About page and explains why
  they are not on the map; the serious tier is the measurable stand-in.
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
- DuckDB-WASM reads Parquet only through an extension it downloads from
  extensions.duckdb.org at runtime. The site therefore ships Arrow IPC files
  (core engine, no extension) and turns extension autoloading off, so it never
  depends on a third-party server.
- MapLibre is pinned to version 5: deck.gl 9.4's interleaved mode reads
  MapLibre internals (map.transform) that version 6 removed, which crashes
  rendering. Revisit when deck.gl supports MapLibre 6.
- The basemap is drawn without labels: label layers need font files from
  protomaps.github.io, and the site should not depend on other servers.
  Station names come from the site's own data (tooltips).
- A dev server answers missing files with index.html (status 200), so file
  checks in the site read the PMTiles signature instead of trusting the status.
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
9. Absolute risk is shown next to every relative number ("about 1 in 25,000
   entries", rounded to two significant figures). Multiples of the city rate
   alone make tiny risks sound alarming.
10. Year-over-year per-ride numbers always carry the fare-evasion caveat
   (uncounted riders shrink the denominator, so recent rates are overstated).
11. "The city at this hour" is ridership weighted (the rate a random rider
   faces), and a station's overall category compares it with the city over
   the same mix of hours.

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
- Version 3 (current): two candidates, chosen by the held-out year.
  additive = station + hour of week + year (every station shares the city's
  weekly shape). shape = additive + borough shape + station shape, where the
  shapes live on 10 coarse blocks (5 parts of the day x weekday or weekend);
  station shapes are non-centered with a learned scale (sigma_shape),
  borough shapes get a fixed Normal(0, 0.3) prior (4 or 5 boroughs are too
  few to learn a scale; a learned one gave r_hat 1.013). The shape model is
  used only if it beats additive by more than 2 standard errors of the
  per-station log likelihood difference; ties go to the simpler model.
  The winner is then refitted on 2022 to the latest year, and published
  rates are at the latest year's level. Shape fits use 2,500 draws because
  sigma_shape mixes slowly when crimes are few (serious tier).
  On synthetic data the shape model gained only +3.6 (standard error 4.7);
  real data are different (see baselines): station patterns are real for
  all victim crimes, not yet detectable for serious crimes.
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
- Model v3, first real run (December 2026 data, through 2026-09-30):
  all victim crimes: shape beats additive by +326.6 (standard error 55.6),
  so shape is used; held-out log likelihood vs hour only: shape +1,165.8,
  additive +839.2, raw -8,726.1; calibration 88% of 424 stations; published
  fit 2022 to 2026, r_hat 1.004, min ESS 1,151. inspect_shapes.py: every
  strong pattern points the same way in the raw counts. Two mechanisms:
  end-of-line stations spike late at night (Flushing-Main St 7: Friday and
  Saturday nights about 4.1x on 94 crimes; 34 St-Hudson Yards 7; Van
  Cortlandt Park-242 St 1), because crimes on overnight trains are recorded
  where the train ends; stadium stations dip on event evenings (Mets-Willets
  Point 0.36x, 161 St-Yankee Stadium 0.39x on weekday evenings) because
  crowds lower the per-ride rate. Others (Canal St 6 J Z N Q R W weekday
  5am to 8am 2.7x on 36 crimes, Junction Blvd 7 weekday 4pm to 7pm 2.7x on
  49) are well supported but unexplained. Thin ones (155 St C, 9 crimes)
  are heavily shrunk, as intended. The site shows these as "What stands out
  here" (rule: 90% range excludes 1 and effect at least 1.5x) with notes on
  both mechanisms. Final serious fit with 2,000 draws: r_hat 1.005, all
  checks pass; categories (all crimes): 79 well above, 95 above, 161
  around, 62 below, 29 well below. Serious: shape +24.3 (standard error 14.0), not a
  clear win, additive kept; additive +181.7, calibration 95%. Published
  serious fit had r_hat 1.010 with 1,000 draws (failed the < 1.01 check);
  draws raised to 2,000. Shape fits take about 3 to 4 minutes each.
- Category counts moved when "the city" became ridership weighted (v3):
  174 stations clearly above, 91 clearly below (v2 compared with the typical
  station: 126 and 123). Busy stations have lower per-ride rates and carry
  most riders, so the average ride is safer than the average station.
If a rebuild differs a lot from these, investigate before moving on.

## Deployment (decided December 2026)
- GitHub Actions runs everything weekly (Mondays 09:17 UTC) and on demand
  ("Run workflow"). Standard runners are free and unlimited on public
  repositories (4 vCPU, 16 GB). GitHub Pages serves the static site:
  supports HTTP range requests (PMTiles), 1 GB site limit, soft limit of
  100 GB bandwidth a month. Site is about 40 MB (35 MB basemap).
- Two jobs: build, then deploy. Deploy runs only if build succeeded, so a
  failed check never reaches the public site; the last good version stays.
- data/raw (about 150 MB) is kept in the Actions cache between runs (new
  key each run, restored by prefix). If evicted, the fetch scripts download
  everything again. The basemap is cached per month and rebuilt with the
  pmtiles CLI from its Docker image (PMTILES env var in setup_basemap.sh).
- fetch_complaints.py records the dataset's rowsUpdatedAt (Socrata
  metadata) with each year's query, so newly published NYPD data is picked
  up and unchanged weeks download nothing. Without this, the current year
  would never refresh once cached.
- Public repositories lose scheduled workflows after 60 days without
  activity; the workflow re-enables itself through the API on each
  scheduled run.
- Requirements: repository public; secret SOCRATA_APP_TOKEN; Pages source
  "GitHub Actions"; pyproject.toml and uv.lock committed (uv sync --locked).
- Upgrade path if traffic exceeds the Pages bandwidth: move only
  nyc.pmtiles to Cloudflare R2 (no egress fees) and change its URL in
  src/map.ts. Cloudflare Pages alone cannot host it (25 MiB file limit).
- Actions use Node 24 versions (Node 20 was removed from GitHub Actions in
  September 2026): checkout v6, cache v5, setup-node v6, configure-pages
  v6, upload-pages-artifact v5, deploy-pages v5.

## Known limitations (must appear in the write-up)
- Only reported crimes are included; underreporting varies by offense.
- Ridership counts paid entries only: transfers and fare evaders are missing,
  so stations with heavy fare evasion look riskier per ride than they are,
  and recent years look riskier than earlier ones.
- Homicides are absent from the subway premise data and too rare to model.
- Stations, not trains: crimes on trains are recorded at a station.
- Current-year data lags by a few months.
- Hour of occurrence is approximate (reporter rounding).

## Status
Update this line as steps finish.
Done: fetch, inspect, clean complaints; fetch and verify ridership; station
matching; join into per-station, per-hour-of-week rates; model v1 with
backtest; model v2 (fast); serious-tier model; first exploration, which
found the winner-takes-all matching artifact (now fixed by shared weights).
Pandera checks and run_pipeline.py done. Site steps 1 to 5 done: data path,
3D map, station page (#/station/<id>), trip planner (#/plan/<from>/<to>),
"How we know" page (#/about). Model v3 (additive vs shape, chosen by the
held-out year) run on real data; baselines recorded above. GitHub Actions workflow written
(.github/workflows/rebuild.yml); next: first run on GitHub, then the
write-up, README and decision notes.
