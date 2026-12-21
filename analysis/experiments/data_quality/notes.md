# Data quality notes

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

## Image-side validity screen (added 2026-12-21, after review)

Motivation: a degenerate frame (all-white/all-black capture, camera fault) would
skew every model's reading of it, so such rows should be invalid. Ran the full
scan before writing the check, to learn whether the data is rich enough for this
failure mode to matter:

- **Full-archive scan (all 110,839 PNGs, grayscale mean/std/extreme-pixel
  fraction): zero degenerate frames.** Per-frame std ranges 25.1–81.9 (a uniform
  frame would be ~0); no frame exceeds 16% extreme pixels; per-frame means span
  37.0–173.6 with none near the black/white ends.
- **Brightness does not confound accuracy:** joining frame stats to inference
  rows, accuracy is flat across brightness quintiles (0.350–0.357) and the
  extreme-brightness tail (≤94 or ≥107 mean luminance, n=3,419) shows no error
  elevation (acc 0.335 vs 0.350 baseline, mean |offset| ~equal).
- So the screen is implemented as a **regression guard** in the data-quality workstream with loose
  thresholds (std<10, >90% extreme pixels, mean outside [20, 235]) — it would
  catch a genuinely broken capture but not chase benign lighting variation.
  Any degenerate frame referenced by a kept row fails the data-quality verdict.
- Per-frame stats are cached at `data/frame_stats.csv` (git-ignored) because the
  full scan reads ~21 GB; delete the cache to force a rescan. The cache makes
  re-runs ~1 s instead of ~4 min.

## Report terseness (2026-12-22, after review)

The report was verbose for what is a basic observation — most days had full
cadence, some gaps existed. Rewritten so each check states its result in one
line and only expands when something is actually wrong:

- Coverage: one headline line (days at full cadence vs short), then a single
  sentence splitting short days into large-gap vs near-full with the worst miss
  named — instead of a 10-row table.
- Gaps: per-provider duplicate rows of the same outage collapsed into one line
  ("Aug 30 → Sep 05: 5.9 days, all 4 providers").
- Integrity/failures/validity: one line each; detail tables appear only on
  failure (duplicates, NULL offsets, missing frames, degenerate frames).
- Verdict unchanged in substance (still YES); the report is now ~25 lines
  instead of ~60.
