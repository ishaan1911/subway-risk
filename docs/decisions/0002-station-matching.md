# 0002. Match crimes to stations with names and coordinates together

Status: accepted, December 2026

## Context
NYPD records a station name and coordinates for each subway crime, but
neither is reliable alone:
- Names are generic or outdated. "86 STREET" is seven different stations;
  PACIFIC STREET was renamed years ago.
- About 130 coordinate points are shared defaults (district offices,
  placeholders). One Manhattan point carries 19 station names. Matching by
  coordinates alone sent Columbus Circle crimes to 50 St.

## Decision
Two passes. First, crimes with trustworthy coordinates are matched using
distance and name similarity together. Second, crimes at default points are
shared across candidate stations in proportion to what the first pass
learned (same name, same transit district). Every crime's shares add to
exactly 1. Unclear cases stay unresolved rather than guessed, and
hand-checked exceptions live in a CSV, each with a reason.

## Why
- Each source fixes the other's failure mode.
- Proportional sharing replaced an earlier winner-takes-all rule, which made
  145 St (1) look extreme and its sibling stations unrealistically safe.
  Sharing keeps totals right without inventing precision.

## Evidence
76% of crimes match by close distance plus a matching name, with a median
distance of 54 m. 0.2% (91 crimes, mostly district offices) stay unresolved.
The pipeline stops if more than 15% are unresolved or no stations load.

## Consequences
Stations that rely heavily on shared crimes are flagged as lower confidence
and drawn see-through. A few busy Manhattan stations still look safer than
they likely are, because NYPD rarely records crimes at them by name.
