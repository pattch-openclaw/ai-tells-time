# Re-integration notes

Findings recorded as the work happens (the "markdown cells" of the script layout).

## Pre-implementation reconnaissance (2026-12-21)

Facts verified directly against `data/ingest/` before writing any experiment code:

- Both DBs have identical schema (`inference_results`, 13 columns); DuckDB's
  sqlite scanner reads them without conversion.
- Spans are disjoint as documented: prod 2026-08-07T15:00 → 2026-08-30T18:49 UTC;
  dev real data 2026-09-05T17:10 → 2026-10-26T18:44 UTC, plus the stray test row
  (dev id=2, 2026-08-06T10:45, `local`, guess "3:15", no image reference).
- Zero duplicate (timestamp, provider) pairs across the two DBs — the seam is clean.
- Exactly four providers in both DBs; `model_name == provider_family` in every row.
- 5 rows lack microseconds: the stray Aug 6 test row + 4 legitimate exact-minute
  captures in Sep–Oct (Sep 28, Oct 6, Oct 14, Oct 19). Matches PLAN.md §2.
- No non-failure row has a NULL `parsed_time`; no failure row has one.
  `is_accurate` agrees with `ABS(guessed_offset_minutes) <= 5` in every row.
- Failure rows: claude 154, gemini 58, openai 1, local 0. Claude's failures are
  dominated by guesses clustered around 20:27–20:42 (a parsing/quota artifact worth
  a look in the failure-taxonomy workstream); gemini's are mostly the literal string "Error". Failures are not
  concentrated at particular reference hours.
- Image archive: 110,839 PNGs under `ai-tells-time-output/` inside the zip (plus
  `__MACOSX` junk entries). All 106,861 distinct referenced frames exist in the
  zip — zero missing. Full membership re-check belongs to the data-quality workstream.

## Decisions baked into the loader (`src/ai_tells_analysis/db.py`)

- Canonical filter: four main providers AND `captured_image_filename IS NOT NULL`
  (this drops exactly the stray test row; no other row lacks a reference).
- Timestamps cast to `TIMESTAMPTZ WITH TIME ZONE`, session timezone UTC.
- `source_db` column retained ('prod'/'dev') for provenance in downstream reports.

## Revision (2026-12-21, after review)

- The report now lists every dropped row with its explicit `drop_reasons`
  (provider-not-in-main-four / no-image-reference), plus a prose statement of the
  two filter rules mirrored from `db.py`. Previously the table showed only a
  boolean `no_image` flag and the reason had to be inferred; a row failing both
  rules would have been ambiguous. Fallback text changed from "none beyond the
  stray test row" (which assumed the known outcome) to a neutral "none — every
  raw row passed both filters".
