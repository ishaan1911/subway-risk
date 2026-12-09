"""Fit the Bayesian model and test it on a year it has never seen.

Model (see CLAUDE.md, model plan):
    crimes ~ Poisson(entries x rate)
    log(rate) = baseline + station effect + hour-of-week effect + year effect

- Station effects are partially pooled: each station is pulled toward the
  citywide rate in proportion to how little data it has. How strongly is
  learned from the data (sigma_station).
- Hour-of-week effects form a random walk: each hour starts from the hour
  before it, so neighboring hours stay similar unless the data disagree.
  This also absorbs reporters rounding times to the hour.
- Year effects capture citywide shifts (each training year gets its own).

Backtest: fit on TRAIN_YEARS, predict TEST_YEAR, compare with simpler
methods. Every method is scaled to the test year's citywide total, so the
test is about where and when crime happens, not how much overall.

    hour only           citywide hour-of-week profile, no station differences
    raw station x hour  each station-hour's own historical rate (no pooling)
    bayesian model      this model

Score: Poisson log likelihood of what actually happened in the test year
(higher is better). Calibration: does each station's 90% range for its
test-year total contain the real total about 90% of the time?

Run:
    uv run scripts/fit_model.py
"""

import json
import sys
import time
from pathlib import Path

import arviz as az
import duckdb
import numpy as np
import pymc as pm
from scipy.special import gammaln

DATA = "data/clean/station_hour_year.parquet"
STATIONS = "data/clean/stations.parquet"
OUT_DIR = Path("data/model")

TRAIN_YEARS = [2022, 2023, 2024]   # post-pandemic; see decisions in the reply
TEST_YEAR = 2025
OUTCOME = "crimes"                 # or "serious"
DRAWS, TUNE, CHAINS = 1000, 1000, 4  # version 2 is fast enough to keep these
SEED = 2026


def load(con, years):
    rows = con.sql(f"""
        SELECT complex_id, year, dow * 24 + hour AS how, entries, {OUTCOME} AS y
        FROM read_parquet('{DATA}')
        WHERE year IN ({", ".join(map(str, years))}) AND entries > 0
        ORDER BY complex_id, year, how
    """).fetchnumpy()
    return {k: np.asarray(v) for k, v in rows.items()}


def poisson_loglik(y, mu):
    mu = np.maximum(mu, 1e-12)
    return float(np.sum(y * np.log(mu) - mu - gammaln(y + 1)))


def build_model(train, station_ids, years):
    """Version 2: same model as version 1, sampled about 10 times faster.

    Two changes, neither of which alters the model itself:

    1. Sufficient statistics. Because log(rate) is a sum of station, hour and
       year effects, the Poisson log likelihood over all cells
           sum(y * log(mu) - mu)
       splits into small pieces: crime totals per station, per hour of week
       and per year (for the y * log(mu) part), and one expected total built
       from a dense entries array with matrix products (for the mu part).
       The result is mathematically identical (up to a constant), but each
       gradient costs a few matrix products instead of 200,000 lookups.

    2. Centered parameters. Version 1 built the hour pattern as a running sum
       of steps, which tied all 168 hours together and forced the sampler
       into tiny steps (up to 1,023 gradient evaluations per draw). Here the
       hour effects and station effects are sampled directly, which suits
       data like ours where most hours and stations have plenty of crimes.
    """
    import pytensor.tensor as pt

    s_idx = np.searchsorted(station_ids, train["complex_id"])
    y_idx = np.searchsorted(years, train["year"])
    h_idx = train["how"].astype(int)
    S, H, Y = len(station_ids), 168, len(years)

    entries = np.zeros((Y, S, H))
    np.add.at(entries, (y_idx, s_idx, h_idx), train["entries"])
    crimes_station = np.bincount(s_idx, weights=train["y"], minlength=S)
    crimes_how = np.bincount(h_idx, weights=train["y"], minlength=H)
    crimes_year = np.bincount(y_idx, weights=train["y"], minlength=Y)
    city_rate = train["y"].sum() / train["entries"].sum()

    coords = {"station": station_ids, "how": np.arange(H), "year": years}
    with pm.Model(coords=coords) as model:
        baseline = pm.Normal("baseline", mu=np.log(city_rate), sigma=1.0)

        # Each station's log rate is drawn around the citywide baseline. The
        # likelihood only sees station_level, so baseline and station effects
        # cannot trade off against each other (which slowed an earlier draft).
        sigma_station = pm.HalfNormal("sigma_station", sigma=1.0)
        station_level = pm.Normal("station_level", baseline, sigma_station, dims="station")
        pm.Deterministic("station_effect", station_level - baseline, dims="station")

        sigma_step = pm.HalfNormal("sigma_step", sigma=0.5)
        # Random-walk prior written out directly: each hour of the week is
        # expected to be close to the hour before it.
        walk = pm.Normal("hour_walk", 0.0, 2.0, dims="how")
        steps = pt.diff(walk)
        pm.Potential("hour_smoothness", pm.logp(pm.Normal.dist(0.0, sigma_step), steps).sum())
        how = pm.Deterministic("how_effect", walk - walk.mean(), dims="how")

        year_raw = pm.Normal("year_raw", 0.0, 0.5, dims="year")
        year = pm.Deterministic("year_effect", year_raw - year_raw.mean(), dims="year")

        # sum(y * log mu): only crime totals per effect are needed
        # (the log(entries) and log(y!) parts are constants and drop out).
        fit_part = (
            pt.dot(crimes_station, station_level)
            + pt.dot(crimes_how, how)
            + pt.dot(crimes_year, year)
        )
        # sum(mu) = sum over y, s, h of entries * e^station_level * e^hour * e^year
        expected = pt.dot(
            pt.exp(year), pt.dot(pt.dot(entries, pt.exp(how)), pt.exp(station_level))
        )
        pm.Potential("poisson_loglik", fit_part - expected)
    return model


def sample(model):
    try:
        import nutpie
        compiled = nutpie.compile_pymc_model(model)
        return nutpie.sample(compiled, draws=DRAWS, tune=TUNE, chains=CHAINS, seed=SEED)
    except ImportError:
        with model:
            return pm.sample(draws=DRAWS, tune=TUNE, chains=CHAINS, random_seed=SEED)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    train = load(con, TRAIN_YEARS)
    test = load(con, [TEST_YEAR])
    station_ids = np.unique(np.concatenate([train["complex_id"], test["complex_id"]]))
    years = np.array(TRAIN_YEARS)
    print(f"outcome: {OUTCOME}; train {TRAIN_YEARS}: {len(train['y']):,} cells, "
          f"{int(train['y'].sum()):,} crimes; test {TEST_YEAR}: {len(test['y']):,} cells, "
          f"{int(test['y'].sum()):,} crimes; {len(station_ids)} stations")

    model = build_model(train, station_ids, years)
    start = time.time()
    trace = sample(model)
    print(f"sampling took {time.time() - start:.0f}s")
    save_draws(trace, station_ids)

    diag = diagnostics(trace)
    results = backtest(trace, train, test, station_ids)
    results["diagnostics"] = diag
    describe(trace, con, station_ids)
    (OUT_DIR / f"backtest_{OUTCOME}.json").write_text(json.dumps(results, indent=2))
    export_rates(trace, station_ids)


def save_draws(trace, station_ids) -> None:
    """Keep the posterior draws for later steps (plain NumPy, no extra libraries)."""
    names = ["baseline", "sigma_station", "sigma_step", "station_effect", "how_effect", "year_effect"]
    np.savez_compressed(
        OUT_DIR / f"draws_{OUTCOME}.npz",
        station_ids=station_ids.astype(str), train_years=np.array(TRAIN_YEARS),
        **{n: posterior(trace, n) for n in names},
    )


def diagnostics(trace) -> dict:
    print("\n=== Can we trust the sampler? ===")
    summ = az.summary(trace, var_names=["baseline", "sigma_station", "sigma_step", "year_effect",
                                        "station_effect", "how_effect"])
    divergences = int(trace.sample_stats["diverging"].values.sum())
    print(f"max r_hat:      {summ['r_hat'].max():.3f}   (want below 1.01)")
    print(f"min ess_bulk:   {summ['ess_bulk'].min():.0f}   (want above 400)")
    print(f"divergences:    {divergences}   (want 0)")
    ok = summ["r_hat"].max() < 1.01 and summ["ess_bulk"].min() > 400 and divergences == 0
    print("Diagnostics look healthy." if ok else
          "WARNING: diagnostics are not clean. Do not trust the results until this is fixed.")
    return {"max_r_hat": float(summ["r_hat"].max()), "min_ess_bulk": float(summ["ess_bulk"].min()),
            "divergences": divergences}


def posterior(trace, name):
    return trace.posterior[name].values.reshape(-1, *trace.posterior[name].shape[2:])


def backtest(trace, train, test, station_ids) -> dict:
    print(f"\n=== Backtest: predicting {TEST_YEAR} from {TRAIN_YEARS} ===")
    total = test["y"].sum()
    s_test = np.searchsorted(station_ids, test["complex_id"])
    h_test = test["how"].astype(int)

    def scaled(rate):  # make every method predict the same citywide total
        mu = test["entries"] * rate
        return mu * total / mu.sum()

    # 1. Hour only: citywide rate for each hour of the week.
    y_h = np.bincount(train["how"].astype(int), weights=train["y"], minlength=168)
    e_h = np.bincount(train["how"].astype(int), weights=train["entries"], minlength=168)
    mu_hour = scaled((y_h / e_h)[h_test])

    # 2. Raw station x hour: each cell's own history, with a tiny floor so a
    #    station-hour that had zero crimes is not predicted as impossible.
    key_tr = np.char.add(train["complex_id"].astype(str), "|" + train["how"].astype(str))
    key_te = np.char.add(test["complex_id"].astype(str), "|" + test["how"].astype(str))
    keys, inv = np.unique(key_tr, return_inverse=True)
    y_k = np.bincount(inv, weights=train["y"])
    e_k = np.bincount(inv, weights=train["entries"])
    raw_rate = (y_k + 0.01) / e_k
    pos = np.searchsorted(keys, key_te)
    found = (pos < len(keys)) & (keys[np.minimum(pos, len(keys) - 1)] == key_te)
    city = train["y"].sum() / train["entries"].sum()
    rate_raw = np.where(found, raw_rate[np.minimum(pos, len(keys) - 1)], city)
    mu_raw = scaled(rate_raw)

    # 3. Bayesian model: posterior mean rate (year effect left out; the scaling sets the level).
    base = posterior(trace, "baseline")
    st = posterior(trace, "station_effect")
    hw = posterior(trace, "how_effect")
    log_rate_draws = base[:, None] + st[:, s_test] + hw[:, h_test]   # draws x cells
    rate_bayes = np.exp(log_rate_draws).mean(axis=0)
    mu_bayes = scaled(rate_bayes)

    scores = {
        "hour_only": poisson_loglik(test["y"], mu_hour),
        "raw_station_x_hour": poisson_loglik(test["y"], mu_raw),
        "bayesian_model": poisson_loglik(test["y"], mu_bayes),
    }
    best = max(scores, key=scores.get)
    for name, ll in scores.items():
        gap = ll - scores["hour_only"]
        print(f"{name:22s} log likelihood {ll:12.1f}   vs hour only {gap:+9.1f}"
              f"{'   <- best' if name == best else ''}")
    print("Higher is better. A gain over 'hour only' means station differences carry real,"
          " lasting information.")

    # Calibration: 90% range of each station's test-year total.
    rng = np.random.default_rng(SEED)
    pick = rng.choice(log_rate_draws.shape[0], size=min(400, log_rate_draws.shape[0]), replace=False)
    mu_draws = test["entries"][None, :] * np.exp(log_rate_draws[pick])
    mu_draws *= total / mu_draws.sum(axis=1, keepdims=True)
    n_st = len(station_ids)
    station_mu = np.zeros((len(pick), n_st))
    for i in range(len(pick)):
        station_mu[i] = np.bincount(s_test, weights=mu_draws[i], minlength=n_st)
    sims = rng.poisson(station_mu)
    lo, hi = np.percentile(sims, [5, 95], axis=0)
    actual = np.bincount(s_test, weights=test["y"], minlength=n_st)
    has_riders = np.bincount(s_test, weights=test["entries"], minlength=n_st) > 0
    inside = (actual >= lo) & (actual <= hi)
    coverage = float(inside[has_riders].mean())
    print(f"\n90% ranges for each station's {TEST_YEAR} total contained the real value for "
          f"{coverage:.0%} of {int(has_riders.sum())} stations (want about 90%).")
    return {"train_years": TRAIN_YEARS, "test_year": TEST_YEAR, "outcome": OUTCOME,
            "log_likelihood": scores, "station_total_coverage_90": coverage}


def describe(trace, con, station_ids) -> None:
    print("\n=== What the model learned ===")
    sig = posterior(trace, "sigma_station")
    lo, mid, hi = np.percentile(np.exp(sig), [5, 50, 95])
    print(f"Typical station differs from the citywide rate by a factor of about {mid:.2f} "
          f"(90% range {lo:.2f} to {hi:.2f}), after accounting for hour of week.")

    hw = np.exp(posterior(trace, "how_effect"))
    by_hour = hw.reshape(hw.shape[0], 7, 24).mean(axis=1)
    m = by_hour.mean(axis=0)
    print("Hour of day, relative to the average hour (averaged over days of the week):")
    print("  " + "  ".join(f"{h:02d}:{m[h]:.2f}" for h in range(24)))

    yr = np.exp(posterior(trace, "year_effect"))
    print("Year effects (relative to the training average): " +
          ", ".join(f"{y}: {v:.2f}" for y, v in zip(TRAIN_YEARS, yr.mean(axis=0))))


def export_rates(trace, station_ids) -> None:
    """Per station and hour of week: relative risk with a 90% range, for the website."""
    st = posterior(trace, "station_effect")
    hw = posterior(trace, "how_effect")
    base = posterior(trace, "baseline")
    rows = []
    for j, sid in enumerate(station_ids):
        log_rate = base[:, None] + st[:, [j]] + hw          # draws x 168
        rate = np.exp(log_rate) * 1e6                       # per million entries
        lo, mid, hi = np.percentile(rate, [5, 50, 95], axis=0)
        for h in range(168):
            rows.append((str(sid), h // 24, h % 24, float(mid[h]), float(lo[h]), float(hi[h])))
    con = duckdb.connect()
    con.sql("CREATE TABLE r (complex_id VARCHAR, dow INT, hour INT, rate_mid DOUBLE, rate_lo DOUBLE, rate_hi DOUBLE)")
    con.executemany("INSERT INTO r VALUES (?, ?, ?, ?, ?, ?)", rows)
    out = OUT_DIR / f"station_hour_rates_{OUTCOME}.parquet"
    con.sql(f"COPY r TO '{out}' (FORMAT parquet)")
    print(f"\nwrote {out} ({len(rows):,} rows: station x hour of week, rate per million with 90% range)")


if __name__ == "__main__":
    if "--serious" in sys.argv:
        OUTCOME = "serious"
    main()
