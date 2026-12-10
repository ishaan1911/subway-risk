# NYC subway: risk per ride

**Live site: [ishaan1911.github.io/subway-risk](https://ishaan1911.github.io/subway-risk/)**

How likely is a subway rider in New York to become the victim of a reported
crime, at a given station and hour of the week? This project answers that
per ride, not per station, using ten years of NYPD complaint records and MTA
hourly ridership (about 60,000 crimes and 12.1 billion entries). Every
estimate comes with an uncertainty range, and the model is tested on a year
it never saw before any number is published.

![3D map of risk per ride by station, Friday 11pm: Grand Central is below the city rate](docs/screenshot.png)

## The question

Raw crime counts say the busiest stations at the busiest hours are the most
dangerous. That mostly measures crowds. The real question is:

> Once you account for how many people ride, does a rider's risk depend on
> when and where they ride, and does the past predict the next year?

## What the data say

- **The hour matters most.** The 2am hour carries 0.2% of entries but 3.9% of
  victim crimes. Per ride it is about **28 times riskier** than the 7am hour
  (raw data, 2017 to 2026 excluding the pandemic years). Rush hour is the
  safest time to ride: more crimes in total, far fewer per rider.
- **Stations differ, but less than raw counts suggest.** After partial
  pooling, 161 of 426 stations are not clearly different from the city. Busy
  hubs have many crimes because they have many riders.
- **Stations have their own rhythms.** For all victim crimes, a model that
  lets each station have its own weekly pattern predicts the held-out year
  clearly better. It found two mechanisms without being told: end-of-line
  stations spike late at night (Flushing-Main St, Friday and Saturday nights,
  about 4x what its level predicts), because crimes on overnight trains are
  recorded where the train ends; stadium stations dip on event evenings
  (Mets-Willets Point, about 0.4x), because crowds lower the per-ride rate.
- **Most of the recent rise in subway complaints is enforcement.** Fare
  evasion and similar offenses rose about 11 times from 2019 to 2025 while
  victim crimes fell about 9% in raw counts. The site counts only crimes
  with victims.
- **Per-ride risk in 2025 was about 19% above 2019** (serious crimes about
  35%), with a caveat: ridership counts only paid entries, and fare evasion
  has grown, so recent per-ride rates are overstated by an unknown amount.

## How we know it works

The model is trained on 2022 to 2024 and asked to predict where and when
crimes happen in 2025. Every method is scaled to the same citywide total, so
the test measures where and when, not how much.

| Method | Held-out log likelihood vs baseline |
|---|---|
| Raw history per station and hour | -8,726 |
| City pattern only (baseline) | 0 |
| Bayesian: station level x city pattern | +839 |
| **Bayesian: plus station-specific patterns (chosen)** | **+1,166** |

- Using each station's raw history is far worse than ignoring stations
  altogether: small stations with a few unlucky years look dangerous, then
  regress. Partial pooling fixes this.
- The richer model is used only if it wins by more than two standard errors.
  All victim crimes: +326.6 (standard error 55.6), clear win. Serious crimes:
  +24.3 (standard error 14.0), not clear, so the simpler model is kept.
- **Calibration:** 90% ranges for each station's 2025 total contained the
  real total for 88% of stations (serious: 95%).
- **Sampler health:** r-hat below 1.01, effective sample size above 400 and
  zero divergences, checked automatically on every rebuild.

## How it works

```mermaid
flowchart LR
  A[NYPD complaints<br/>NYC Open Data] --> C[Clean<br/>victim crimes by offense code]
  B[MTA hourly ridership<br/>data.ny.gov] --> E
  C --> D[Match crimes to stations<br/>names + coordinates, shared weights]
  D --> E[Rates table<br/>station x year x day x hour]
  E --> F[Bayesian models<br/>PyMC + nutpie]
  F --> G[Backtest on held-out year<br/>choose model]
  G --> H[Export small Arrow files]
  H --> I[Static site<br/>DuckDB-WASM + deck.gl + MapLibre]
  V{{Pandera and cross-table checks<br/>after every stage}} -.-> C & D & E & F
```

- **Pipeline:** Python with DuckDB over Parquet files. No database server:
  the work is analytical (scan, join, aggregate), which is what DuckDB is
  built for.
- **Checks:** Pandera schemas and cross-table rules after every stage. The
  pipeline stops on the first failure, so bad data cannot reach the site.
- **Model:** hierarchical Poisson regression with ridership as exposure.
  Station levels are partially pooled toward the city, the weekly pattern is
  a smooth random walk over 168 hours, and station-specific patterns live on
  10 coarse blocks of the week, pulled toward their borough's.
- **Site:** fully static. DuckDB-WASM runs SQL in the browser over small
  Arrow files, deck.gl draws 3D columns on a self-hosted MapLibre basemap
  (Protomaps PMTiles), and Observable Plot draws the charts. No backend, no
  API keys, no third-party servers at runtime.
- **Deployment:** GitHub Actions rebuilds everything every Monday and
  publishes to GitHub Pages only if every check passed. A failed week leaves
  the last good version online.

## What the site does

![Flushing-Main St: late nights stand out, an end-of-line effect](docs/station.png)

- **3D map:** one column per station. Height is risk per ride at the chosen
  hour; color compares the station with the city. Play through 24 hours.
- **Station page:** the full week as a heatmap, one day hour by hour against
  the city, what stands out about this station, and how far to trust it.
- **Trip planner:** risk at your start and destination at your travel time,
  and whether leaving up to two hours earlier or later would help.
- **How we know:** the backtest, calibration, the trend over time, why
  murders are shown as context rather than modeled, and the limits.

Every relative number sits next to an absolute one ("about 1 in 25,000
entries"), because "2x the city" alone can make a tiny risk sound alarming.

## Limits

- **Reported crimes only.** Underreporting varies by offense and place.
- **Stations, not trains.** A crime on a moving train is recorded at a
  station, so no stretch of track can be rated.
- **Paid entries only.** Fare evaders and transfers are not counted, which
  overstates per-ride risk where evasion is common, and in recent years.
- **Murders are too rare to model** (about 3 to 10 a year against more than a
  billion entries) and are absent from the subway premise records. They are
  shown as yearly context.
- **Not a prediction for any one trip.** These are averages over thousands of
  hours. The site never labels a station "dangerous".

## Design decisions

The four with the most reasoning behind them have a full note (context,
decision, alternatives, evidence):

- [What to measure: victim crimes per ride](docs/decisions/0001-what-to-measure.md)
- [Matching crimes to stations with names and coordinates together](docs/decisions/0002-station-matching.md)
- [A pooled Bayesian model, chosen by a year it never saw](docs/decisions/0003-model-and-model-choice.md)
- [Weekly rebuild on GitHub Actions, hosted on GitHub Pages](docs/decisions/0004-weekly-rebuild-on-github.md)

The rest in one line each:

- **DuckDB, not Postgres:** the work is analytical (scan, join, aggregate),
  so a columnar engine over Parquet files beats a transactional database
  server, and the same engine runs in the browser.
- **Arrow files, not Parquet, in the browser:** DuckDB-WASM reads Parquet
  through an extension downloaded from a third-party server at runtime;
  Arrow needs nothing extra.
- **No backend:** the data changes at most weekly, so a static site has
  nothing to scale, patch or pay for.
- **No API keys or outside servers at runtime:** the basemap is self-hosted
  and drawn without labels, because label fonts would come from another
  server. MapLibre is pinned to version 5 until deck.gl supports version 6.
- **Murders as context, not on the map:** 3 to 10 a year is too rare to
  measure by station or hour; any station-level number would be noise.
- **No demographics, no "dangerous" labels:** five categories relative to
  the city, assigned only when 95% of the posterior agrees, with reliability
  flags shown on every station.

## Run it yourself

Needs [uv](https://docs.astral.sh/uv/), Node 24, and a free app token from
[NYC Open Data](https://data.cityofnewyork.us) (your profile, Developer Settings).

```bash
export SOCRATA_APP_TOKEN=your-token
uv sync
uv run scripts/run_pipeline.py        # fetch, clean, match, model, export (about an hour the first time)
bash scripts/setup_basemap.sh         # NYC basemap (needs: brew install pmtiles)
cd site && npm install && npm run dev
```

`uv run scripts/run_pipeline.py --no-fetch` reruns everything from the
downloaded data.

## Data

- NYPD Complaint Data Historic (`qgea-i56i`) and Current Year to Date
  (`5uac-w243`), NYC Open Data
- MTA Subway Hourly Ridership (`t69i-h2me`, `wujg-7c2s`, `5wq4-mkjj`) and MTA
  Subway Stations and Complexes (`5f5g-n3cz`), data.ny.gov
- Basemap: [Protomaps](https://protomaps.com), © OpenStreetMap contributors

Victim and suspect demographics are never stored: they do not answer "how
risky is my ride", and a public crime map with them invites profiling.
