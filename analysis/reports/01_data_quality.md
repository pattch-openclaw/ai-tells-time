# WS1 — Data quality report

## Coverage

- 76 days of data; 66 at full cadence (local 1440/day, externals 288/day), 10 short.

Short days: 2 large-gap days (2026-08-07, 2026-09-05); 8 near-full days, missing at most 315 rows (local, 2026-10-26).

## Gaps (>90 min)

- Aug 30 → Sep 05: 5.9 days, all 4 providers (documented stream outage)

## Integrity

- duplicate (timestamp, provider) rows: 0
- successful rows with NULL parsed_time/offset: 0
- is_accurate inconsistent with |offset| ≤ 5: 0
- referenced frames missing from the image archive: 0 (of 106,861 referenced; 3,978 archived frames unreferenced, e.g. recording-outage periods)

## Image validity screen

- 110,839 frames scanned; degenerate (near-uniform) frames: 0; referenced by kept rows: 0

## Failures

- 213 failed inferences: claude 154, gemini 58, openai 1

## Verdict

- dataset clean for downstream work: YES
