# AI Tells Time — Data Analysis Plan

**Status:** Plan of record (2026-12-15). Stream complete; this effort analyzes the
collected inference data retrospectively.

## 1. Scope

- **Analysis target: `prod_inference.db` only** (53,366 rows, 2026-08-07 15:00 →
  2026-08-30 18:49 UTC). This is where the live stream ran and the real models were exercised.
- `dev_inference.db` is retained in the data store for **historical purposes only** and is
  **not** analyzed (it contains Sep 5 – Oct 26 data of uncertain provenance).
- Google Drive backup DBs were removed from the local store; the Drive folder remains the
  bulk archive.
- **Known data gaps are real** (script crashes that were not resurrected — not backup omissions):
  - ~35 h recording outage Aug 6–7 2026: the stream captured images continuously, but
    inference results were never written to any DB. No data to recover.
  - Full stream outage Aug 30 – Sep 5 2026: captures and recording both stopped. The prod
    dataset simply ends Aug 30 18:49 UTC.
- **Out of scope:** recovering image-only periods by re-running vision models on the frames;
  TTS/streaming artifacts; any analysis of the dev DB.

## 2. Data inventory

| Asset | Location | Contents |
|---|---|---|
| `prod_inference.db` | `analysis/data/backup/` (validated copy in `analysis/data/ingest/`) | 53,366 inference rows, 4 providers |
| `dev_inference.db` | same | 117,624 rows — historical only |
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
- Timestamp format is near-uniform ISO-8601 UTC (`+00:00`); a handful of rows lack
  microseconds (cosmetic; handle in parsing).
- Image joins: every prod row references a captured frame filename; all referenced frames
  exist in the zip. Extract frames **selectively** (the zip is 21 GB; disk budget does not
  allow unpacking everything).

## 3. Workstreams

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
  day-of-week, and drift across Aug 7 → Aug 30 (weekly rolling accuracy).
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

WS1 → WS2 → WS3 → WS4 → WS5 → (WS6 if warranted) → SUMMARY.
WS1 and WS2 first because everything downstream depends on the data-quality picture and
the headline numbers.