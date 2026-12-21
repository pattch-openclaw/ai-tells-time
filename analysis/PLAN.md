# AI Tells Time — Data Analysis Plan

**Status:** Plan of record (2026-12-15; revised same day — scope expanded after
discovering the dev DB holds real stream data recorded in error after the Aug 30
outage; see WS0. Revised 2026-12-21 — §4.1 adds the analysis structure decision:
scripts + shared library instead of notebooks. Revised 2026-12-22 — added WS2 (image
outlier detection & invalidation) as a gate immediately after WS1, and renumbered the
workstreams so the sequence matches the execution order: WS0 re-integration → WS1 data
quality → **WS2 outlier gate** → WS3 leaderboard → WS4 error structure → WS5 failure
taxonomy → WS6 temporal → WS7 frame-level (optional)). Stream complete; this effort
analyzes the collected inference data retrospectively.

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
  `analysis/reports/reintegration.md` inspection log.

### WS1 — EDA & data quality report
- Coverage: rows/day histogram vs expected cadence (1,440 local + 288×3 external); identify
  sub-hour gaps inside the prod window.
- Anomalies: timestamp format variants, duplicate timestamps, NULL offsets on successful
  rows, image-reference integrity.
- **Image-side validity screen (added 2026-12-21):** degenerate frames (near-uniform
  brightness — all-white/all-black captures, camera faults) would skew every model's
  reading of the frame and should invalidate the row. Full-archive scan of cheap
  per-frame stats (mean/std/extreme-pixel fraction) completed 2026-12-21: **zero
  degenerate frames** across all 110,839 PNGs (min std 25.1; no frame >16% extreme
  pixels), and accuracy is flat across brightness quintiles — so the screen is a
  regression guard in WS1, not a cleanup step. Thresholds live in WS1's run.py.
- Deliverable: `analysis/reports/data_quality.md` + gap table.

### WS2 — Image outlier detection & invalidation (added 2026-12-22; numbered WS2
so the sequence name matches the execution order — it runs immediately after WS1)

**Goal:** find frames that are significantly out of distribution relative to the rest of
the corpus — any class of anomaly, not just the degenerate-brightness case WS1's validity
screen covers (all-white/all-black captures, camera faults). Such frames skew every model's
reading and should invalidate the affected rows. WS1's screen is a structural regression
guard with loose thresholds; this workstream is the statistical hunt.

**Position in the pipeline: a gate, not an analysis workstream.** Outlier detection,
manual inspection, and approve/discard decisions happen **before** WS3–WS7 run, so no
analysis result is ever computed on a corpus that hasn't been screened. The output of this
workstream is a *validated dataset*, consumed by everything downstream.

**Corpus structure that shapes the methods:** the frames are *not* i.i.d. — a fixed camera
watches a fixed clock, so "normal" is extremely tight (same scene geometry, same lighting
rig) with slow drift (day/night, seasons) and occasional legitimate variation (glare, a hand
passing). Outliers must therefore be defined **relative to local/temporal context**, not the
global distribution, or every dark-at-2am frame becomes a false positive.

**Two categorical approaches** (chosen to cover disjoint failure-mode classes; a third
approach was considered and deferred — see below):

**A. Learned-representation OOD detection (structural anomalies).**
Run a pretrained vision backbone as a *frozen* feature extractor (DINOv2, CLIP ViT-B/32, or
SigLIP) over all 110,839 frames → ~300 MB of embeddings. In embedding space apply classical
outlier detection: **Isolation Forest** (cheap baseline), **kNN distance / LOF** (local
density — flags frames odd relative to their lighting/temporal neighbors), and **Mahalanobis
/ GMM** on the bulk (parametric OOD score). Catches *structural* anomalies that pixel
statistics cannot: occluded clock, camera knocked askew, foreign object in frame, a frame
from a different scene entirely. One-time GPU extraction (minutes); every detector then runs
in seconds and is cheap to iterate.

**B. Temporal residual detection (transient/scene-change anomalies).**
The scene is static, so register each frame to a reference (phase correlation / ECC alignment)
and score the **residual**: pixels that changed when nothing should have. Directly detects
hand-in-frame, occlusion onset, glare flare, camera shift — with clean, interpretable scores.
Complemented by change-point / MAD-residual detection over the per-frame feature *sequence*
(so a frame is flagged for deviating from its ±N-minute neighbors, suppressing day/night
false positives). Runs on CPU or GPU; extremely high precision for this specific rig.

**Why these two:** A and B cover disjoint failure-mode classes — A finds frames that are
*semantically* wrong (wrong scene, damaged structure), B finds frames that *changed* when
they shouldn't have (transient events). Together they span the realistic anomaly space for a
fixed-camera corpus; a single approach would leave one class unscreened.

**Deferred (not built until A/B show a gap):** autoencoder reconstruction error (complementary
structural detector, heavier to tune), deep one-class methods (Deep SVDD, PU-learning —
published SOTA-ish but heavier), and the targeted registration residual folded into B's
machinery rather than standing alone.

**Validation (what makes the output "statistically meaningful" rather than a pile of flags):**
- **Synthetic anomaly injection:** corrupt held-out frames in known ways (whiteout, blackframe,
  blur, occlusion patch, JPEG-crush, shift) and measure each detector's recall/precision —
  calibrates thresholds objectively instead of by eyeballing.
- **Human-in-the-loop top-k:** inspect the top 50–100 flags per detector via WS7's
  selective-extraction machinery; use as a small validation set.
- **Cross-method consensus:** an outlier only one detector flags is unconfirmed; outliers
  flagged by *independent* methods (A and B, plus WS1's screen) are the ones worth acting on.
- **Downstream correlation:** the ultimate discriminator — do flagged frames show elevated
  signed error across providers? If not, they're benign variation. (WS1 already established
  brightness quintiles do *not* correlate with accuracy, so this is a real test.)

**Gating:** runs **before WS3–WS7** (no analysis on an unscreened corpus) and before any
task-specific model training (STATUS.md goal #2). Depends on WS1's validity screen existing
(it provides the baseline feature extractor and the cache pattern).

**Approve/discard workflow (the point of the gate):**
1. Detectors A and B produce a ranked candidate list with scores.
2. Candidates are extracted (WS7's selective-extraction machinery) and **manually inspected**.
3. Each candidate is **approved** (genuine anomaly → row invalidated, frame excluded from
   the validated dataset) or **discarded** (benign variation → row kept). Decisions are
   recorded with rationale in the report — this is a human-in-the-loop step, not automatic.
4. The validated dataset (canonical rows minus invalidated ones) is what WS3–WS7 and any
   training pipeline consume; the outlier list and decision log travel with it.

- Deliverable: `analysis/reports/image_outliers.md` (candidate list, scores, inspection
  decisions + rationale) + flagged-frame gallery (git-ignored) + a machine-readable validated
  dataset manifest (`analysis/data/validated_manifest.json`, git-ignored) listing invalidated
  rows and the approved-outlier frames, consumed by downstream workstreams.

### WS3 — Model leaderboard
- Per provider (and per provider × time bucket, since models were swapped undetectably):
  n, accuracy (±5 min) with Wilson confidence intervals, mean/median absolute offset,
  within-1-min / within-2-min rates.
- Deliverable: `analysis/reports/leaderboard.md` + charts.

### WS4 — Error structure
- Circular signed-error histograms per provider (clock-face polar plot + linear unwrap).
- Attractor analysis: do models cluster on stereotyped times (10:10, 12:00, :30, …)?
- Offset autocorrelation: do consecutive guesses share the same error (systematic
  misreading vs random noise)?
- Deliverable: `analysis/reports/error_structure.md`.

### WS5 — Failure & guess-text taxonomy
- All `inference_failure` rows in the prod window: what did the raw `time_guess` contain?
- Text mining of `time_guess` across all rows: format compliance, refusals, verbose
  answers, repeated identical guesses.
- Deliverable: `analysis/reports/failure_taxonomy.md`.

### WS6 — Temporal effects
- Accuracy/offset by hour-of-day in **PST** (stream-local time; glare/lighting hypothesis),
  day-of-week, and **full-run drift**: weekly rolling accuracy across the entire
  re-integrated span (Aug 7 → Oct 26) — do the models degrade, improve, or hold over
  the ~12-week run? The Aug 30 – Sep 5 outage gap sits mid-timeline.
- Deliverable: `analysis/reports/temporal.md`.

### WS7 — Frame-level analysis (optional, depends on WS4/WS5 findings)
- Selectively extract frames for interesting rows only (e.g., all failures, worst offsets,
  attractor hits) from the zip without full unpacking.
- Characterize conditions (glare, angle, hand position) behind systematic errors.
- Deliverable: `analysis/reports/frames.md` + extracted-frame gallery (git-ignored).

### Reporting
- Each workstream writes markdown + PNG charts to `analysis/reports/` (see §4.1 for the
  structure; committed to the repo so results are shareable without running anything).
- A final `analysis/reports/SUMMARY.md` aggregates findings.
- All analysis is reproducible from `analysis/data/ingest/` via the experiment scripts
  under `analysis/experiments/` (see §4.1); dependencies declared in `analysis/pyproject.toml`
  and installed as an editable package (`uv pip install -e analysis/ -e .`).

## 4. Tooling & layout

```
analysis/
  PLAN.md            <- this file
  README.md          <- data-store rules
  ingest.py          <- backup -> validated working copies + manifest
  pyproject.toml     <- package metadata + dependencies (editable install)
  .venv is at the repo root (uv workspace); see root SETUP.md
  data/              <- git-ignored (backup/, ingest/, images/)
  lib/stream_analysis/  <- shared library package (§4.1)
  experiments/       <- one directory per workstream (§4.1)
  reports/           <- generated markdown + PNG charts, committed (§4.1)
```

Conventions: `data/backup/` is read-only; scripts read `data/ingest/`; analysis code
queries SQLite directly (no conversion); PST for stream-local time display, UTC for storage.

### 4.1 Analysis structure: experiments, not notebooks

**Decision (2026-12-21): the working format is structured scripts + a shared library,
not Jupyter notebooks.** Rationale, so a future session does not relitigate it:

- Notebooks exist for *interactive* iteration (live kernel, inline plots, tweak-and-rerun).
  Neither participant in this project gets that modality: the human works from executed
  artifacts, and the agent has no persistent kernel state between turns. The one real loss
  — visual chart iteration — is recovered by scripts saving PNGs that the agent can `read`
  back as images, comment on, and re-run against.
- Notebooks-as-working-format cost more than they return here: JSON to edit, outputs to
  strip, hidden in-memory state, "did you run all cells?" reproducibility drift.
- A script-per-experiment layout makes reproducibility *structural*: a runner executes
  every experiment in order from `data/ingest/` and regenerates all reports.
- Shared definitions (circular signed error, ±5-min accuracy, Wilson intervals) live in
  one library module instead of being copy-pasted across workstreams.

Layout:

```
analysis/
  lib/stream_analysis/
    __init__.py
    paths.py       # where the data lives + scope constants (MAIN_PROVIDERS, table name)
    loader.py      # connections, row reads, and basic slices (counts, gaps, integrity)
                   # — every experiment starts here
    db_writer.py   # builds the canonical artifact; the only module that writes
    metrics.py     # shared metric definitions: circular signed error (12-hour clock
                   # face), ±5-min accuracy flag, Wilson confidence intervals
    plotting.py    # consistent chart styling; save-to-reports convention
    reporting.py   # markdown report builder (mdformat-normalized, deterministic)
  experiments/
    reintegration/
      run.py       # entry point: uv run python -m experiments.reintegration.run (from analysis/)
      notes.md     # findings written as the work happens (the "markdown cells")
    data_quality/        # same shape: run.py + notes.md
    ...                  # one directory per workstream, named for the work (not a number)
  reports/         # generated output: <name>.md + *.png (named for content), committed
```

Rules:
- Experiments import from `stream_analysis` only; no cross-experiment imports.
  Each experiment is independently runnable and idempotent (re-running regenerates its
  outputs deterministically from `data/ingest/`).
- Interpretation lives in each experiment's `notes.md`, next to the code that produced it.
- Charts are saved as PNGs into `analysis/reports/` by the plotting layer; markdown reports
  reference them by relative path. Reports and charts are **committed** so results can be
  shared by pointing at the repo — no setup required to read them.
- A top-level runner (e.g. `analysis/run_all.py` or a Makefile target) executes WS0→WS7
  in order and fails fast on the first error.
- **Notebook export is an end-stage rendering step, not an authoring format.** Once the
  experiments are stable, a small export script (jupytext or nbformat) can assemble them
  into a single shareable `analysis.ipynb` with reports' markdown and chart PNGs embedded.
  If polished external-facing reports are ever wanted, Quarto over the same outputs is the
  alternative rendering layer. Neither is built until the experiments exist.

## 5. Execution order

WS0 → WS1 → **WS2 (gate)** → WS3 → WS4 → WS5 → WS6 → (WS7 if warranted) → SUMMARY.

- WS0 first: every downstream workstream consumes the re-integrated dataset.
- WS1 next: the data-quality picture and headline numbers everything after depends on.
- **WS2 is a gate between WS1 and the analysis workstreams.** Outlier detection, manual
  inspection, and approve/discard decisions happen *before* WS3–WS7 run, so no analysis
  result is computed on an unscreened corpus. Its output — the validated dataset — is what
  WS3–WS7 consume. It also gates any task-specific model training (STATUS.md goal #2).
- WS7 (frame-level characterization) follows naturally: WS2 produces the candidate outlier
  set and inspection decisions; WS7 extracts and characterizes the approved frames.