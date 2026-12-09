#!/usr/bin/env bash
# Download a dark NYC basemap as one PMTiles file for the site.
#
# Protomaps publishes a daily build of the whole world as a single file.
# `pmtiles extract` copies only the NYC area out of it, using HTTP range
# requests, so we never download the planet.
#
# Needs the pmtiles CLI:  brew install pmtiles
# Run from the project root:  bash scripts/setup_basemap.sh
# GitHub Actions runs the CLI from its official Docker image instead, by
# setting PMTILES (see .github/workflows/rebuild.yml).
set -euo pipefail

OUT="site/public/data/nyc.pmtiles"
BBOX="-74.30,40.45,-73.65,40.95"   # minLon,minLat,maxLon,maxLat: the five boroughs with margin
MAXZOOM=14                          # buildings appear at 14; MapLibre zooms in further on its own

PMTILES="${PMTILES:-pmtiles}"
command -v "${PMTILES%% *}" >/dev/null || { echo "pmtiles CLI not found. Install it: brew install pmtiles"; exit 1; }

# Builds are named by date (YYYYMMDD). Find the newest one that exists.
BUILD=""
for days_ago in $(seq 0 20); do
  d=$(date -v-"${days_ago}"d +%Y%m%d 2>/dev/null || date -d "-${days_ago} days" +%Y%m%d)
  if curl -sfI "https://build.protomaps.com/${d}.pmtiles" >/dev/null; then BUILD=$d; break; fi
done
[ -n "$BUILD" ] || { echo "No Protomaps build found in the last 20 days. See https://maps.protomaps.com/builds/"; exit 1; }

echo "Using Protomaps build ${BUILD}"
mkdir -p "$(dirname "$OUT")"
$PMTILES extract "https://build.protomaps.com/${BUILD}.pmtiles" "$OUT" --bbox="$BBOX" --maxzoom="$MAXZOOM"
echo "Wrote $OUT ($(du -h "$OUT" | cut -f1))"
