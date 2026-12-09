"""Run the whole pipeline in order, checking the data after each stage.

If any step or check fails, the run stops right there, so a bad download
or a broken match never reaches the model or the website. This is the
script GitHub Actions will run every week.

Run:
    uv run scripts/run_pipeline.py              everything, including downloads
    uv run scripts/run_pipeline.py --no-fetch   reuse downloaded data (fast)
"""

import subprocess
import sys
import time

STEPS = [
    ("fetch",  ["fetch_complaints.py"]),
    ("",       ["clean_complaints.py"]),
    ("",       ["validate.py", "--stage", "clean"]),
    ("fetch",  ["fetch_ridership.py"]),
    ("fetch",  ["fetch_ridership.py", "--verify"]),
    ("",       ["match_stations.py"]),
    ("",       ["validate.py", "--stage", "match"]),
    ("",       ["build_rates.py"]),
    ("",       ["validate.py", "--stage", "rates"]),
    ("",       ["fit_model.py"]),
    ("",       ["fit_model.py", "--serious"]),
    ("",       ["validate.py", "--stage", "model"]),
    ("",       ["export_site_data.py"]),
]


def main() -> None:
    skip_fetch = "--no-fetch" in sys.argv
    start = time.time()
    for kind, args in STEPS:
        if kind == "fetch" and skip_fetch:
            continue
        label = " ".join(args)
        print(f"\n{'=' * 70}\n>>> {label}\n{'=' * 70}", flush=True)
        t = time.time()
        result = subprocess.run([sys.executable, f"scripts/{args[0]}", *args[1:]])
        if result.returncode != 0:
            print(f"\nSTOPPED: '{label}' failed (exit code {result.returncode}). Nothing after it ran.")
            sys.exit(result.returncode)
        print(f"<<< {label} done in {time.time() - t:.0f}s", flush=True)
    print(f"\nPipeline finished in {time.time() - start:.0f}s. All checks passed.")


if __name__ == "__main__":
    main()
