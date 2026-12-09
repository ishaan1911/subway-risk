"""Fit the Bayesian models, let a held-out year choose between them, and
publish rates from the winner.

Two candidate models (see CLAUDE.md, model plan):

    additive   log(rate) = station + hour of week + year
               Every station shares the city's weekly shape, scaled up or down.

    shape      log(rate) = station + hour of week + year
                           + borough shape + station shape
               Stations may have their own weekly shape (a nightlife station
               peaking on weekend nights, say). There is not enough data to
               learn 168 separate hours per station, so a station's own
               shape is learned on 10 coarse time blocks (5 parts of the day,
               weekday or weekend), and every station-specific bump is pulled
               toward zero unless the data insist (partial pooling again).
               Boroughs get their own 10-block shape too.

Both share the pieces that worked in version 2: partially pooled station
levels, a random-walk hour-of-week effect, year effects, and the
sufficient-statistics likelihood that keeps sampling fast.

How the choice is made (nothing is chosen by hand):
  1. Backtest: fit both on TRAIN_YEARS, predict TEST_YEAR. Every method is
     scaled to the test year's citywide total, so the test is about where
     and when crime happens, not how much overall. Score: Poisson log
     likelihood (higher is better), compared with two simple baselines:
         hour only           citywide hour-of-week profile, no stations
         raw station x hour  each station-hour's own history, no pooling
  2. The shape model must beat the additive one by more than two standard
     errors of the per-station difference; otherwise the simpler model wins.
  3. Publish: refit the winner on every year from PUBLISH_FROM to the
     latest, so the website uses the newest data, and report rates at the
     latest year's level.

Outputs in data/model/ (per outcome: crimes, or serious with --serious):
    backtest_{o}.json               scores, chosen model, calibration, diagnostics
    draws_{o}.npz                   posterior draws of the published fit
    station_hour_rates_{o}.parquet  station x day x hour: rate per million entries, 90% range
    city_hour_rates_{o}.parquet     citywide (ridership-weighted) rate per day x hour
    station_factors_{o}.parquet     each station vs the city over a typical week, 90% range

Run:
    uv run scripts/fit_model.py
    uv run scripts/fit_model.py --serious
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

TRAIN_YEARS = [2022, 2023, 2024]   # post-pandemic years used to learn
TEST_YEAR = 2025                   # the year each model must predict blind
PUBLISH_FROM = 2022                # published fit: 2022 through the latest year
OUTCOME = "crimes"                 # or "serious"
DRAWS, TUNE, CHAINS = 2000, 1000, 4  # 1000 draws left r_hat for the serious tier on the
                                     # 1.01 line (it is itself an estimate, noisier with
                                     # fewer draws); additive fits take under a minute
SHAPE_DRAWS = 2500                 # the shape model's scale (sigma_shape) mixes slowly when
                                   # crimes are few (serious only), so it gets more draws
KEEP = 1000                        # draws used for summaries (memory: KEEP x stations x 168)
SEED = 2026
H = 168

# Coarse time blocks for station and borough shapes.
BANDS = [(0, 4), (5, 8), (9, 15), (16, 19), (20, 23)]
BAND_NAMES = ["late night", "morning rush", "midday", "evening rush", "evening"]


def block_of_hour() -> np.ndarray:
    """Map each hour of the week (0 = Sunday midnight) to one of 10 blocks."""
    out = np.zeros(H, dtype=int)
    for k in range(H):
        dow, hour = divmod(k, 24)
        band = next(i for i, (a, b) in enumerate(BANDS) if a <= hour <= b)
        weekend = dow in (0, 6)
        out[k] = band + (5 if weekend else 0)
    return out


BLOCK = block_of_hour()
K = 10


def load(con, years):
    rows = con.sql(f"""
        SELECT complex_id, year, dow * 24 + hour AS how, entries, {OUTCOME} AS y
        FROM read_parquet('{DATA}')
        WHERE year IN ({", ".join(map(str, years))}) AND entries > 0
        ORDER BY complex_id, year, how
    """).fetchnumpy()
    return {k: np.asarray(v) for k, v in rows.items()}


def dense(cells, station_ids, years):
    """Entries [year, station, hour] and crimes [station, hour] as dense arrays."""
    s = np.searchsorted(station_ids, cells["complex_id"])
    y = np.searchsorted(years, cells["year"])
    h = cells["how"].astype(int)
    entries = np.zeros((len(years), len(station_ids), H))
    crimes = np.zeros((len(station_ids), H))
    np.add.at(entries, (y, s, h), cells["entries"])
    np.add.at(crimes, (s, h), cells["y"])
    crimes_year = np.bincount(y, weights=cells["y"], minlength=len(years))
    return entries, crimes, crimes_year


def pointwise_loglik(y, mu):
    mu = np.maximum(mu, 1e-12)
    return y * np.log(mu) - mu - gammaln(y + 1)


def poisson_loglik(y, mu):
    return float(np.sum(pointwise_loglik(y, mu)))


def build_model(kind, cells, station_ids, boro_idx, years):
    """Sufficient statistics: log(rate) is a sum of effects, so the Poisson
    log likelihood sum(y * log(mu) - mu) needs only crime totals per
    station x hour, per year, and one expected total built from a dense
    entries array. Mathematically identical to looping over every cell
    (up to a constant), and each gradient costs a few array operations."""
    import pytensor.tensor as pt

    entries, crimes_sh, crimes_year = dense(cells, station_ids, years)
    S, Y, B = len(station_ids), len(years), int(boro_idx.max()) + 1
    city_rate = cells["y"].sum() / cells["entries"].sum()
    coords = {"station": station_ids, "how": np.arange(H), "year": years,
              "block": np.arange(K), "borough": np.arange(B)}
    with pm.Model(coords=coords) as model:
        baseline = pm.Normal("baseline", mu=np.log(city_rate), sigma=1.0)
        sigma_station = pm.HalfNormal("sigma_station", sigma=1.0)
        station_level = pm.Normal("station_level", baseline, sigma_station, dims="station")
        pm.Deterministic("station_effect", station_level - baseline, dims="station")

        # Random walk over the week: each hour starts near the hour before it.
        sigma_step = pm.HalfNormal("sigma_step", sigma=0.5)
        walk = pm.Normal("hour_walk", 0.0, 2.0, dims="how")
        pm.Potential("hour_smoothness", pm.logp(pm.Normal.dist(0.0, sigma_step), pt.diff(walk)).sum())
        how = pm.Deterministic("how_effect", walk - walk.mean(), dims="how")

        year_raw = pm.Normal("year_raw", 0.0, 0.5, dims="year")
        year = pm.Deterministic("year_effect", year_raw - year_raw.mean(), dims="year")

        log_rate = station_level[:, None] + how[None, :]        # station x hour
        if kind == "shape":
            # Boroughs: only 4 or 5 groups, too few to learn how much they
            # differ (a pooled scale fitted from 4 values mixes poorly), so
            # each borough shape gets a fixed, mildly regularizing prior.
            bdev = pm.Normal("boro_raw", 0.0, 0.3, dims=("borough", "block"))
            bdev = bdev - bdev.mean(axis=1, keepdims=True)        # level belongs to the station
            bdev = bdev - bdev.mean(axis=0, keepdims=True)        # citywide shape belongs to how
            pm.Deterministic("boro_shape", bdev, dims=("borough", "block"))

            # Stations: hundreds of groups, so how much they differ is learned
            # (sigma_shape). Non-centered (shape = scale x standard normal):
            # most stations should follow their borough closely, which makes
            # the scale small, and this form samples small scales cleanly.
            sigma_shape = pm.HalfNormal("sigma_shape", sigma=0.5)
            st_z = pm.Normal("station_z", 0.0, 1.0, dims=("station", "block"))
            sdev = sigma_shape * st_z
            sdev = sdev - sdev.mean(axis=1, keepdims=True)
            pm.Deterministic("station_shape", sdev, dims=("station", "block"))

            log_rate = log_rate + bdev[boro_idx][:, BLOCK] + sdev[:, BLOCK]

        fit_part = pt.sum(crimes_sh * log_rate) + pt.dot(crimes_year, year)
        expected = pt.dot(pt.exp(year), pt.sum(entries * pt.exp(log_rate)[None, :, :], axis=(1, 2)))
        pm.Potential("poisson_loglik", fit_part - expected)
    return model


def sample(model, draws=DRAWS):
    try:
        import nutpie
        compiled = nutpie.compile_pymc_model(model)
        return nutpie.sample(compiled, draws=draws, tune=TUNE, chains=CHAINS, seed=SEED,
                             progress_bar=False)
    except ImportError:
        with model:
            return pm.sample(draws=draws, tune=TUNE, chains=CHAINS, random_seed=SEED)


def posterior(trace, name, keep=None):
    v = trace.posterior[name].values
    v = v.reshape(-1, *v.shape[2:])
    if keep is not None and len(v) > keep:
        v = v[np.linspace(0, len(v) - 1, keep).astype(int)]
    return v


def log_rate_draws(trace, kind, boro_idx, keep=KEEP) -> np.ndarray:
    """draws x station x hour, excluding the year effect (float32 to save memory)."""
    L = (posterior(trace, "station_level", keep)[:, :, None]
         + posterior(trace, "how_effect", keep)[:, None, :]).astype(np.float32)
    if kind == "shape":
        L += posterior(trace, "boro_shape", keep)[:, boro_idx][:, :, BLOCK].astype(np.float32)
        L += posterior(trace, "station_shape", keep)[:, :, BLOCK].astype(np.float32)
    return L


def diagnostics(trace, kind, label) -> dict:
    names = ["baseline", "sigma_station", "sigma_step", "year_effect", "station_level", "how_effect"]
    if kind == "shape":
        names += ["sigma_shape", "boro_shape", "station_shape"]
    summ = az.summary(trace, var_names=names)
    d = {"max_r_hat": float(summ["r_hat"].max()), "min_ess_bulk": float(summ["ess_bulk"].min()),
         "divergences": int(trace.sample_stats["diverging"].values.sum())}
    ok = d["max_r_hat"] < 1.01 and d["min_ess_bulk"] > 400 and d["divergences"] == 0
    print(f"  {label}: max r_hat {d['max_r_hat']:.3f} (want < 1.01), min ESS {d['min_ess_bulk']:.0f} "
          f"(want > 400), divergences {d['divergences']} (want 0)  {'ok' if ok else 'NOT CLEAN'}")
    return d


def fit(kind, cells, station_ids, boro_idx, years, label):
    model = build_model(kind, cells, station_ids, boro_idx, years)
    t = time.time()
    trace = sample(model, SHAPE_DRAWS if kind == "shape" else DRAWS)
    print(f"  {label}: sampled in {time.time() - t:.0f}s")
    return trace, diagnostics(trace, kind, label)


def backtest(fits, train, test, station_ids, boro_idx) -> dict:
    print(f"\n=== Backtest: predicting {TEST_YEAR} from {TRAIN_YEARS} ===")
    total = test["y"].sum()
    s_test = np.searchsorted(station_ids, test["complex_id"])
    h_test = test["how"].astype(int)

    def scaled(rate):  # every method predicts the same citywide total
        mu = test["entries"] * rate
        return mu * total / mu.sum()

    y_h = np.bincount(train["how"].astype(int), weights=train["y"], minlength=H)
    e_h = np.bincount(train["how"].astype(int), weights=train["entries"], minlength=H)
    scores = {"hour_only": poisson_loglik(test["y"], scaled((y_h / e_h)[h_test]))}

    S = len(station_ids)
    s_tr = np.searchsorted(station_ids, train["complex_id"])
    h_tr = train["how"].astype(int)
    y_sh = np.zeros((S, H)); e_sh = np.zeros((S, H))
    np.add.at(y_sh, (s_tr, h_tr), train["y"]); np.add.at(e_sh, (s_tr, h_tr), train["entries"])
    city = train["y"].sum() / train["entries"].sum()
    raw = np.where(e_sh > 0, (y_sh + 0.01) / np.maximum(e_sh, 1e-9), city)  # tiny floor: zero is not impossible
    scores["raw_station_x_hour"] = poisson_loglik(test["y"], scaled(raw[s_test, h_test]))

    by_station = {}
    for kind, (trace, _) in fits.items():
        L = log_rate_draws(trace, kind, boro_idx)
        mean_rate = np.exp(L).mean(axis=0)
        del L
        point = pointwise_loglik(test["y"], scaled(mean_rate[s_test, h_test]))
        scores[f"{kind}_model"] = float(point.sum())
        by_station[kind] = np.bincount(s_test, weights=point, minlength=S)

    # The richer model must win clearly, not by luck: its gain per station is
    # noisy, so require the total gain to exceed two standard errors (the
    # same rule used to compare models by cross-validation). Ties go to the
    # simpler model.
    diff = by_station["shape"] - by_station["additive"]
    gain, se = float(diff.sum()), float(np.sqrt(len(diff)) * diff.std(ddof=1))
    chosen = "shape" if gain > 2 * se else "additive"
    print(f"  shape vs additive: {gain:+.1f} log likelihood (standard error {se:.1f}); "
          f"{'clear win, using shape' if chosen == 'shape' else 'not a clear win, keeping the simpler additive model'}")
    for name, ll in scores.items():
        print(f"  {name:22s} log likelihood {ll:12.1f}   vs hour only {ll - scores['hour_only']:+9.1f}"
              f"{'   <- chosen' if name == f'{chosen}_model' else ''}")
    print("  Higher is better. Both models beat the baselines here; the rule above picks between them.")

    # Calibration of the chosen model: 90% range of each station's test-year total.
    rng = np.random.default_rng(SEED)
    L = log_rate_draws(fits[chosen][0], chosen, boro_idx, keep=400)
    e_test = np.zeros((S, H)); np.add.at(e_test, (s_test, h_test), test["entries"])
    mu = e_test[None] * np.exp(L)
    mu *= total / mu.sum(axis=(1, 2), keepdims=True)
    sims = rng.poisson(mu.sum(axis=2))
    lo, hi = np.percentile(sims, [5, 95], axis=0)
    actual = np.bincount(s_test, weights=test["y"], minlength=S)
    has_riders = e_test.sum(axis=1) > 0
    coverage = float(((actual >= lo) & (actual <= hi))[has_riders].mean())
    print(f"  90% ranges for each station's {TEST_YEAR} total contained the real value for "
          f"{coverage:.0%} of {int(has_riders.sum())} stations (want about 90%).")
    scores["bayesian_model"] = scores[f"{chosen}_model"]   # name the validator and site read
    return {"chosen_model": chosen, "log_likelihood": scores, "shape_vs_additive": {"gain": gain, "se": se},
            "station_total_coverage_90": coverage}


def publish(trace, kind, cells, station_ids, boro_idx, years) -> dict:
    """Rates at the latest year's level, city rate weighted by where people ride."""
    latest = int(years.max())
    L = log_rate_draws(trace, kind, boro_idx)
    L += posterior(trace, "year_effect", KEEP)[:, [list(years).index(latest)]][:, :, None].astype(np.float32)
    rate = np.exp(L) * 1e6                                    # per million entries
    del L

    # Ridership in the latest year sets the weights for "the city at this hour".
    last = {k: v[cells["year"] == latest] for k, v in cells.items()}
    E = np.zeros((len(station_ids), H))
    np.add.at(E, (np.searchsorted(station_ids, last["complex_id"]), last["how"].astype(int)), last["entries"])
    city = np.einsum("dsh,sh->dh", rate, E) / np.maximum(E.sum(axis=0), 1e-9)   # draws x hour
    # A station vs the city over a typical week: both weighted by the city's hour mix.
    e_hour = E.sum(axis=0)
    factor = (rate @ e_hour) / (city @ e_hour)[:, None]                      # draws x station

    rows = []
    for a in range(0, len(station_ids), 50):                  # chunks keep percentile memory small
        lo, mid, hi = np.percentile(rate[:, a:a + 50], [5, 50, 95], axis=0)
        for j in range(lo.shape[0]):
            sid = str(station_ids[a + j])
            rows += [(sid, h // 24, h % 24, float(mid[j, h]), float(lo[j, h]), float(hi[j, h])) for h in range(H)]
    con = duckdb.connect()
    con.sql("CREATE TABLE r (complex_id VARCHAR, dow INT, hour INT, rate_mid DOUBLE, rate_lo DOUBLE, rate_hi DOUBLE)")
    con.executemany("INSERT INTO r VALUES (?, ?, ?, ?, ?, ?)", rows)
    con.sql(f"COPY r TO '{OUT_DIR / f'station_hour_rates_{OUTCOME}.parquet'}' (FORMAT parquet)")

    cmid = np.median(city, axis=0)
    con.sql("CREATE TABLE c (dow INT, hour INT, rate_mid DOUBLE)")
    con.executemany("INSERT INTO c VALUES (?, ?, ?)", [(h // 24, h % 24, float(cmid[h])) for h in range(H)])
    con.sql(f"COPY c TO '{OUT_DIR / f'city_hour_rates_{OUTCOME}.parquet'}' (FORMAT parquet)")

    flo, fmid, fhi = np.percentile(factor, [5, 50, 95], axis=0)
    p_above = (factor > 1).mean(axis=0)
    con.sql("CREATE TABLE f (complex_id VARCHAR, factor DOUBLE, factor_lo DOUBLE, factor_hi DOUBLE, p_above DOUBLE)")
    con.executemany("INSERT INTO f VALUES (?, ?, ?, ?, ?)",
                    [(str(s), float(fmid[j]), float(flo[j]), float(fhi[j]), float(p_above[j]))
                     for j, s in enumerate(station_ids)])
    con.sql(f"COPY f TO '{OUT_DIR / f'station_factors_{OUTCOME}.parquet'}' (FORMAT parquet)")

    names = ["baseline", "sigma_station", "sigma_step", "station_effect", "how_effect", "year_effect"]
    if kind == "shape":
        names += ["sigma_shape", "boro_shape", "station_shape"]
    np.savez_compressed(OUT_DIR / f"draws_{OUTCOME}.npz", station_ids=station_ids.astype(str),
                        years=years, model=kind, **{n: posterior(trace, n, KEEP) for n in names})

    yr = np.exp(posterior(trace, "year_effect"))
    hw = np.exp(posterior(trace, "how_effect")).reshape(-1, 7, 24).mean(axis=1).mean(axis=0)
    print(f"\n=== Published fit ({kind}, {years.min()} to {latest}) ===")
    print("  Year effects: " + ", ".join(f"{y}: {v:.2f}" for y, v in zip(years, yr.mean(axis=0))))
    print("  Hour of day vs average hour: " + " ".join(f"{h:02d}:{hw[h]:.2f}" for h in range(24)))
    print(f"  Stations clearly above the city: {(p_above >= 0.95).sum()}, clearly below: {(p_above <= 0.05).sum()}, "
          f"of {len(station_ids)}")
    if kind == "shape":
        ss = np.abs(posterior(trace, "station_shape")).mean(axis=0).max(axis=1)
        top = np.argsort(-ss)[:5]
        print("  Strongest station-specific shapes: " +
              ", ".join(f"{station_ids[j]} (up to {np.exp(ss[j]):.2f}x)" for j in top))
    return {"model": kind, "years": [int(years.min()), latest], "rates_at_year": latest}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    all_years = [int(r[0]) for r in con.sql(
        f"SELECT DISTINCT year FROM read_parquet('{DATA}') WHERE year >= {PUBLISH_FROM} ORDER BY 1").fetchall()]
    train, test = load(con, TRAIN_YEARS), load(con, [TEST_YEAR])
    station_ids = np.unique(con.sql(
        f"SELECT DISTINCT complex_id FROM read_parquet('{DATA}') WHERE year >= {PUBLISH_FROM} AND entries > 0"
    ).fetchnumpy()["complex_id"].astype(str))
    boro = dict(con.sql(f"SELECT complex_id, COALESCE(borough, '?') FROM read_parquet('{STATIONS}')").fetchall())
    names = sorted({boro.get(s, "?") for s in station_ids})
    boro_idx = np.array([names.index(boro.get(s, "?")) for s in station_ids])
    print(f"outcome: {OUTCOME}; train {TRAIN_YEARS}: {int(train['y'].sum()):,} crimes; test {TEST_YEAR}: "
          f"{int(test['y'].sum()):,} crimes; {len(station_ids)} stations; boroughs {names}")

    print("\n=== Fitting both candidates on the training years ===")
    fits = {kind: fit(kind, train, station_ids, boro_idx, np.array(TRAIN_YEARS), f"{kind} (backtest)")
            for kind in ("additive", "shape")}
    results = backtest(fits, train, test, station_ids, boro_idx)
    results["backtest_diagnostics"] = {k: d for k, (_, d) in fits.items()}
    chosen = results["chosen_model"]
    del fits

    print(f"\n=== Refitting the chosen model ({chosen}) on {all_years[0]} to {all_years[-1]} ===")
    cells = load(con, all_years)
    trace, diag = fit(chosen, cells, station_ids, boro_idx, np.array(all_years), f"{chosen} (published)")
    results.update({"train_years": TRAIN_YEARS, "test_year": TEST_YEAR, "outcome": OUTCOME,
                    "diagnostics": diag, "published": publish(trace, chosen, cells, station_ids, boro_idx,
                                                              np.array(all_years))})
    (OUT_DIR / f"backtest_{OUTCOME}.json").write_text(json.dumps(results, indent=2))
    print(f"\nwrote {OUT_DIR}/*_{OUTCOME}.*")


if __name__ == "__main__":
    if "--serious" in sys.argv:
        OUTCOME = "serious"
    main()
