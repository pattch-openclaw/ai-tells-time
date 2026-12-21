# WS1 notes — data quality

Findings recorded as the work happens.

## Design decisions

- Cadence expectation from PLAN.md §2: local = 1,440 rows/day, each external =
  288/day. A "day below cadence" flag uses strict `<` per provider; outage days
  (Aug 30 – Sep 5) and the partial first/last days will show up here by design.
- Gap threshold is 90 minutes between consecutive rows of the same provider —
  generous enough to skip jitter, tight enough to catch the known outages and
  any sub-hour crashes.
- Image integrity is checked against the zip's *basename* set (the zip nests
  everything under `ai-tells-time-output/` and carries `__MACOSX` junk entries).
  Unreferenced PNGs are expected: the archive spans Aug 4 → Oct 26 including the
  Aug 6–7 recording outage where frames exist but no results were written.
