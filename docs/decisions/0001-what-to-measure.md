# 0001. What to measure: victim crimes per ride

Status: accepted, December 2026

## Context
Raw crime counts rank the busiest stations at the busiest hours as the most
dangerous, which mostly measures crowds. And subway complaints mix crimes
with victims and enforcement offenses (fare evasion, drug and weapon
possession, trespass). Fare evasion went from near zero through 2023 to
11,000 to 14,000 a year from 2024; from 2019 to 2025, enforcement offenses
rose about 11 times while victim crimes fell about 9% in raw counts.

## Decision
- **Outcome:** reported crimes with a victim, selected by the numeric NYPD
  offense code (`ky_cd`), never by the text label. Two tiers: serious
  (robbery, felony assault, rape, felony sex crimes, kidnapping, homicide)
  and all victim crimes (adding larceny, misdemeanor assault, harassment).
- **Denominator:** MTA hourly entries, by station and hour of the week, over
  the same time window as the crimes. Risk is reported per million entries
  and as "about 1 in N entries".

## Why
- Per ride answers the rider's question. It also reverses the naive reading:
  the 2am hour carries 0.2% of entries but 3.9% of victim crimes, about 28
  times the per-ride risk of the 7am hour. Rush hour has the most crimes and
  the lowest risk per rider.
- Counting enforcement would show a crime wave that is really a change in
  policing.
- Text labels are unreliable: one offense appears under three labels, labels
  are cut at 30 characters, and one label maps to two codes.

## Alternatives considered
- Counts per station: simple, but measures crowds.
- All complaints: measures policing.
- Serious crimes only: about 1,100 a year, too few to learn station-specific
  patterns (see 0003), so it is offered as a second tier.

## Consequences
- Entries count only paid riders. Fare evaders and transfers are missing, so
  per-ride risk is overstated where evasion is common and in recent years;
  every year-over-year number carries this caveat.
- Very low-entry stations look riskier per entry than they are. They are
  flagged and drawn see-through.
- Murders are absent from the subway premise records and, at 3 to 10 a year
  against more than a billion entries, too rare to model by station or hour.
  They are shown as yearly context, not on the map.
