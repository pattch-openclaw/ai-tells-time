# AI Tells Time — Data Analysis Plan

**Status:** Plan of record (2026-12-15; revised same day — scope expanded after
discovering the dev DB holds real stream data recorded in error after the Aug 30
outage; see WS0). Stream complete; this effort analyzes the collected inference data
retrospectively.

## 1. Scope

- **Analysis targets: `prod_inference.db` + `dev_inference.db`, re-integrated (WS0).**
  The run's recorded results span both DBs: prod holds Aug 7 → Aug 30 (53,366 rows);
  after the Aug 30 outage, the script was restarted **writing to the dev DB in error**
  (lost `--prod` flag), so dev holds Sep 5 → Oct 26 — 117,623 rows of genuine stream
  data, plus one stray manual-test row (Aug 6 10:45, `local`, guess "3:15", no image).
- **WS0 re-integration**: union the two DBs, manually inspect, and keep only the four
  main providers (`local`, `gemini`, `openai`, `claude`) — no extraneous test providers
  are integrated. The re-integrated dataset is the single analysis source for all
  workstreams.
- Google Drive backup DBs were removed from the local store; the Drive folder remains the
  bulk archive.
- **Known data gaps are real** (script crashes that were not resurrected — not backup omissions):
  - ~35 h recording outage Aug 6–7 2026: the stream captured images continuously, but
    inference results were never written to any DB. No data to recover.
  - Full stream outage Aug 30 – Sep 5 2026: captures and recording both stopped. The prod
    dataset simply ends Aug 30 18:49 UTC.
- **Out of scope:** recovering image-only periods by re-running vision models on the frames;
  TTS/streaming artifacts.

## 2. Data inventory

| Asset | Location | Contents |
|---|---|---|
| `prod_inference.db` | `analysis/data/backup/` (validated copy in `analysis/data/ingest/`) | 53,366 inference rows, 4 providers, Aug 7 → Aug 30 |
| `dev_inference.db` | same | 117,624 rows — Sep 5 → Oct 26 real stream data (recorded in error after the Aug 30 outage) + 1 stray test row |
| `ai-tells-time-images.zip` | `analysis/data/backup/` | 110,839 PNG clock captures, Aug 4 → Oct 26 (~0.18 MB each, 640×360) |
| `manifest.json` | `analysis/data/ingest/` | ingest summary + scope note (`analysis_targets: ["prod_inference.db"]`) |

Data facts established during ingestion:

- Providers: `local` (qwen2.5vl:7b) ran every minute; `gemini`, `openai`, `claude` ran every
  5 minutes → ~2,304 rows/day when healthy.
- Ground truth is embedded: `reference_system_time` (UTC) is the actual clock time; the
  `reference` provider is not recorded as its own row.
- Accuracy flag = within ±5 minutes of reference (`is_accurate`); `guessed_offset_minutes`
  is the **absolute** offset — signed error must be recomputed from `parsed_time` vs
  `reference_system_time`, and treated **circularly** (12-hour clock face).
- `model_name` equals `provider_family` in all prod rows — the schema's per-model-version
  tracking never materialized; model swaps cannot be distinguished within a provider.
- Timestamp format is near-uniform ISO-8601 UTC (`+00:00`); 5 rows lack microseconds —
  4 are legitimate exact-minute captures in Sep–Oct, 1 is the stray Aug 6 test row.
- Provider inventory: both current DBs contain exactly the four main providers — no
  extraneous test models remain (unlike the retired Drive-backup dev DB, which had
  `gemini-1.5-flash` test rows).
- Image joins: every prod row references a captured frame filename; the dev DB's stray
  test row has none. All referenced frames exist in the zip. Extract frames
  **selectively** (the zip is 21 GB; disk budget does not allow unpacking everything).

## 3. Workstreams

### WS0 — Data re-integration
- Union `prod_inference.db` + `dev_inference.db` into the canonical analysis dataset.
  The spans are disjoint (prod ends Aug 30 18:49 UTC; dev's real data starts Sep 5
  17:10 UTC), but verify no duplicate/overlapping timestamps at the seam.
- Manual inspection pass before the dataset is trusted:
  - provider/model inventory — expect exactly the four main providers, no test models;
  - the stray Aug 6 10:45 `local` row (manual `record_inference.py` test; guess "3:15",
    no image reference) — drop or quarantine;
  - timestamp format variants (5 rows lack microseconds);
  - image-reference integrity across both DBs.
- Filter rule: keep only `local`, `gemini`, `openai`, `claude`; drop anything else.
- Deliverable: re-integrated dataset under `analysis/data/ingest/` +
  `analysis/reports/00_reintegration.md` inspection log.

### WS1 — EDA & data quality report
- Coverage: rows/day histogram vs expected cadence (1,440 local + 288×3 external); identify
  sub-hour gaps inside the prod window.
- Anomalies: timestamp format variants, duplicate timestamps, NULL offsets on successful
  rows, image-reference integrity.
- Deliverable: `analysis/reports/01_data_quality.md` + gap table.

### WS2 — Model leaderboard
- Per provider (and per provider × time bucket, since models were swapped undetectably):
  n, accuracy (±5 min) with Wilson confidence intervals, mean/median absolute offset,
  within-1-min / within-2-min rates.
- Deliverable: `analysis/reports/02_leaderboard.md` + charts.

### WS3 — Error structure
- Circular signed-error histograms per provider (clock-face polar plot + linear unwrap).
- Attractor analysis: do models cluster on stereotyped times (10:10, 12:00, :30, …)?
- Offset autocorrelation: do consecutive guesses share the same error (systematic
  misreading vs random noise)?
- Deliverable: `analysis/reports/03_error_structure.md`.

### WS4 — Failure & guess-text taxonomy
- All `inference_failure` rows in the prod window: what did the raw `time_guess` contain?
- Text mining of `time_guess` across all rows: format compliance, refusals, verbose
  answers, repeated identical guesses.
- Deliverable: `analysis/reports/04_failure_taxonomy.md`.

### WS5 — Temporal effects
- Accuracy/offset by hour-of-day in **PST** (stream-local time; glare/lighting hypothesis),
  day-of-week, and **full-run drift**: weekly rolling accuracy across the entire
  re-integrated span (Aug 7 → Oct 26) — do the models degrade, improve, or hold over
  the ~12-week run? The Aug 30 – Sep 5 outage gap sits mid-timeline.
- Deliverable: `analysis/reports/05_temporal.md`.

### WS6 — Frame-level analysis (optional, depends on WS3/WS4 findings)
- Selectively extract frames for interesting rows only (e.g., all failures, worst offsets,
  attractor hits) from the zip without full unpacking.
- Characterize conditions (glare, angle, hand position) behind systematic errors.
- Deliverable: `analysis/reports/06_frames.md` + extracted-frame gallery (git-ignored).

### Reporting
- Each workstream writes markdown + PNG charts to `analysis/data/reports/` (git-ignored).
- A final `analysis/reports/SUMMARY.md` aggregates findings.
- All analysis is reproducible from `analysis/data/ingest/` via scripts under `analysis/`
  (to be added per workstream); dependencies pinned in `analysis/requirements.txt`.

## 4. Tooling & layout

```
analysis/
  PLAN.md            <- this file
  README.md          <- data-store rules
  ingest.py          <- backup -> validated working copies + manifest
  requirements.txt   <- gdown, pandas, duckdb, matplotlib
  .venv/             <- uv-managed Python 3.12 env (git-ignored)
  data/              <- git-ignored (backup/, ingest/, images/, reports/)
```

Conventions: `data/backup/` is read-only; scripts read `data/ingest/`; DuckDB queries
SQLite directly (no conversion); PST for stream-local time display, UTC for storage.

## 5. Execution order

WS0 → WS1 → WS2 → WS3 → WS4 → WS5 → (WS6 if warranted) → SUMMARY.
WS0 comes first because every downstream workstream consumes the re-integrated dataset;
WS1 and WS2 next because everything after them depends on the data-quality picture and
the headline numbers.