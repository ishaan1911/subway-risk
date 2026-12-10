# 0003. A pooled Bayesian model, chosen by a year it never saw

Status: accepted, December 2026

## Context
Most station-hours have zero or one crime. A station with three unlucky
nights looks dangerous on raw rates, then regresses the next year. And some
stations plausibly have their own weekly rhythm (a nightlife stop, a
stadium), but a typical station has only a few dozen crimes in the training
years, far too few to learn 168 separate hours.

## Decision
Hierarchical Poisson regression with ridership as exposure, fitted with NUTS
(PyMC and nutpie): station levels partially pooled toward the city, a
smooth random walk over the 168 hours of the week, and year effects.

Every rebuild fits two candidates:
- **additive:** each station's level times the city's weekly pattern;
- **shape:** additive plus a borough pattern and a station pattern on 10
  coarse blocks of the week (5 parts of the day, weekday or weekend), each
  station's pattern pulled toward zero unless its data insist.

Both are trained on 2022 to 2024 and must predict 2025, scored by held-out
Poisson log likelihood with every method scaled to the same citywide total.
The shape model is used only if it wins by more than two standard errors of
the per-station difference; ties go to the simpler model. The winner is
refitted on all years from 2022 for the published numbers.

## Why
- Partial pooling trusts a station's own data only as much as its volume
  supports, which is exactly the small-numbers problem here.
- A held-out year measures prediction, not fit, and the choice between
  models is made by evidence on every rebuild, not by taste. The
  two-standard-error rule guards against picking a richer model by luck.

## Evidence
| Method | Held-out log likelihood vs city pattern |
|---|---|
| Raw history per station and hour | -8,726 |
| additive | +839 |
| shape | +1,166 |

- All victim crimes: shape beats additive by +326.6 (standard error 55.6),
  so shape is used. Serious crimes: +24.3 (standard error 14.0), not clear,
  so additive is kept.
- Calibration: the 90% ranges contained the real 2025 total for 88% of
  stations (serious: 95%). On synthetic data with known station effects,
  the model recovered them (correlation 0.96).
- The strongest station patterns were checked against raw counts
  (scripts/inspect_shapes.py). All pointed the same way, and two mechanisms
  explain most of them, found without being told: end-of-line stations spike
  late at night (Flushing-Main St, Friday and Saturday nights, about 4x),
  because crimes on overnight trains are recorded where the train ends; and
  stadium stations dip on event evenings (Mets-Willets Point, about 0.4x),
  because large crowds lower the per-ride rate.

## Engineering notes
- The first version took 6,647 seconds to sample. Rewriting the likelihood
  with sufficient statistics (crime totals per station and hour, one
  expected-count term) gave identical results in 21 seconds.
- Borough patterns use a fixed prior: with 4 or 5 boroughs, a learned scale
  mixed poorly (r-hat 1.013).
- Every rebuild checks r-hat below 1.01, effective sample size above 400 and
  zero divergences, and stops if any fails.
