# 0004. Weekly rebuild on GitHub Actions, hosted on GitHub Pages

Status: accepted, December 2026

## Context
The site is fully static: about 3 MB of data files plus a 35 MB basemap read
in pieces with HTTP range requests. The pipeline must rerun as NYPD and the
MTA publish new data, without a laptop involved, and a bad data week must
never reach the public site.

## Decision
A GitHub Actions workflow runs every Monday and on demand: fetch new data,
run the whole pipeline with every check, build the site, then deploy to
GitHub Pages in a separate job that runs only if the build passed.

## Why this platform
| Option | Verdict |
|---|---|
| GitHub Pages | Chosen: free, same platform as the pipeline, supports range requests, 1 GB site limit (the site is about 40 MB) |
| Cloudflare Pages | Single files capped at 25 MiB, too small for the basemap |
| AWS S3 + CloudFront | Works, but adds permissions, a distribution and costs for no gain at this scale |

Exit plan: if traffic passes the 100 GB a month soft bandwidth limit, move
only the basemap to Cloudflare R2 (no egress fees) and change one URL.

## Robustness details
- A failed check stops the run; the last good version stays online.
- Raw downloads (about 150 MB) persist in the Actions cache and are saved
  even when a run fails, so no run starts from zero twice.
- The complaints fetch records when NYPD last updated each dataset, so new
  data is picked up and unchanged weeks download nothing. Without this, the
  current year would never refresh once cached, and every rebuild would
  pass its checks while republishing stale data.
- Scheduled workflows in public repositories stop after 60 days without
  activity; each scheduled run re-enables itself through the API.
- Python output is unbuffered, so long downloads show progress in the log.
