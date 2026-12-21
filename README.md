# AI Tells Time

**The stream is over. The data is the project now.**

## Concept

AI Tells Time was a live stream acting as an automated Turing test focused entirely on
visual temporal hallucinations. The stream broadcast a clock. Once per minute, a still
image of the clock was fed to several different Vision AI models, asking them to tell the
time. The responses were collected, scored for accuracy, and presented on stream via
OBS browser-source charts.

A key design philosophy: **AI hallucinations were a feature, not a bug.** The more the
models struggled to read a simple analog clock, the funnier the stream.

## How It Ended

The stream ran from early August through late October 2026 and has been **permanently
turned down**. The proximate cause: OpenAI no longer offers the vision model
(`gpt-4o-mini`) the pipeline depended on. Rather than rebuild the broadcast stack around
a replacement model, the cameras were switched off and the collected data was preserved
as the project's primary asset.

The stream runtime (`main.py`, `src/`) is kept intact for reference and reproduction.
It is no longer deployed anywhere, and no change to it needs to consider a live
broadcast.

## What the Run Collected

- **110,839 clock frames** captured at 640×360 from a webcam pointed at a physical
  analog clock (Aug 4 – Oct 26, 2026)
- **53,366 scored inferences** in the production database (Aug 7 – Aug 30, 2026), each
  with embedded ground truth (`reference_system_time`) and a ±5-minute accuracy flag
- After the Aug 30 outage the pipeline was restarted **writing to the dev database in
  error**; it holds the Sep 5 – Oct 26 results (~117k rows). The analysis re-integrates
  both databases into a single timeline (see `analysis/PLAN.md`, data re-integration)
- **Four models**, tracked separately:

| Model | Provider | Cadence | Rows | Preliminary accuracy (±5 min) |
|---|---|---|---|---|
| gemini-2.5-flash | Google | every 5 min | 6,672 | ~47% |
| qwen2.5vl:7b (local) | self-hosted | every 1 min | 33,350 | ~43% |
| claude-3-5-haiku | Anthropic | every 5 min | 6,672 | ~10% |
| gpt-4o-mini | OpenAI | every 5 min | 6,672 | ~5% |

Preliminary numbers from informal queries — row counts and accuracies above cover the
prod window only; the re-integrated dataset will supersede them. The formal
analysis (confidence intervals, error distributions, failure taxonomy) lives in
`analysis/` (plan: `analysis/PLAN.md`).

Known data gaps are real, not backup omissions: a ~35-hour recording failure (Aug 6–7,
images exist but results were never written) and a full stream outage (Aug 30 – Sep 5).

## Project Goals

### 1. Thoroughly compare the models' performance

- **1a. Standard ML accuracy measures for each model.** Accuracy at the ±5 min threshold
  with confidence intervals, error distributions (mean/median/quantiles), circular error
  on the 12-hour dial, and per-minute breakdowns.
- **1b. A clock-face accuracy heatmap.** A polar heatmap across the dial, binned per
  minute and smoothed — darker where the models are less accurate, brighter where they
  are more accurate. Produced **per model and overall**, showing *where on the clock
  face* vision models fail, not just how often.

Workstream detail: `analysis/PLAN.md`.

### 2. Train task-specific models to beat the off-the-shelf ones

The hypothesis to demonstrate: **low-value off-the-shelf vision models can be beaten
easily** on narrow perception tasks, and small dedicated models do it cheaply. Four
tracks, each trained and evaluated on the collected frames:

- **2a. Low-level computer vision only.** No learning (or minimal): hand segmentation,
  keypoint geometry, dial parsing.
- **2b. Small CNN.** A pretrained backbone fine-tuned on the clock frames, or trained
  from scratch.
- **2c. Vision Transformer.** Fine-tuned or from scratch, same data.
- **2d. Fine-tune an open-weight visual model.** E.g. Qwen2.5-VL-7B — the same model
  that ran locally on-stream — adapted to the clock-reading task.

The dataset is a natural fit: ~110k frames with per-row ground truth, plus the
off-the-shelf models' guesses as the baseline to beat.

### 3. Efficiency comparison

After goal 2: **compute cycles and power draw per model** — trained models and
locally-runnable open-weight models measured directly; API models compared on
provider-reported cost/latency or excluded. The claim to test: the dedicated small
models don't just beat the VLMs on accuracy, they do it at a fraction of the energy
cost.

## The Stream Runtime (historical)

Architecture summary — all code preserved as-is:

- **Orchestration:** Python 3.12 `asyncio` (`main.py`), strict per-provider timeouts
- **Capture:** OBS WebSocket `GetSourceScreenshot` on the `Clock_Camera` source
- **Providers:** Gemini / OpenAI / Claude APIs (strict JSON structured outputs) plus a
  local Ollama model; external providers every 5 minutes, local every minute
- **Storage:** single SQLite database, one row per inference (`inference_results`)
- **On-stream display:** OBS Browser Sources (`obs-assets/charts.html`,
  `obs-assets/inference-results.html`) fed by exported JSON — historical artifacts, kept

### Running the pipeline locally (for reproduction)

```bash
uv sync --all-packages   # workspace: root pipeline + analysis/ package

# Configuration: ~/.config/ai-tells-time/.env (see .env.example / ENVIRONMENT.md)
# Requires OBS WebSocket credentials; API keys per provider you enable.

uv run main.py                              # all providers, dev database
uv run main.py --providers gemini local     # subset of providers
uv run main.py --prod                       # production database
uv run main.py --every-minute               # all providers every minute
uv run main.py --local-model qwen2.5vl:7b   # override local model

uv run capture --resolution 640x360         # single frame capture
uv run cleanup                              # purge temp frames
uv run cleanup --clear-db --prod            # reset a database (careful)

uv run python scripts/view_recent.py        # inspect recent results
uv run pytest                               # test suite
```

### Database schema

The `inference_results` table:

| Column | Type | Description |
|--------|------|-------------|
| `id` | INTEGER | Auto-incrementing primary key |
| `reference_system_time` | DATETIME | The actual clock time when the image was captured (ground truth) |
| `model_name` | TEXT | Model identifier |
| `provider_family` | TEXT | Provider family (gemini, openai, claude, local) |
| `time_guess` | TEXT | The raw output from the model |
| `inference_failure` | BOOLEAN | Whether inference failed (output not parseable) |
| `captured_image_filename` | TEXT | Path to the captured frame |
| `parsed_time` | DATETIME | Parsed time from the guess |
| `guessed_offset_minutes` | INTEGER | **Absolute** difference from reference time, in minutes |
| `is_accurate` | BOOLEAN | Whether guess was within ±5 minutes |
| `webcam_model` | TEXT | Optional webcam model identifier |
| `clock_model` | TEXT | Optional clock model identifier |
| `created_at` | DATETIME | When the record was inserted |

Notes for analysis: `guessed_offset_minutes` is absolute — signed error must be
recomputed from `parsed_time` vs `reference_system_time` and treated circularly (12-hour
dial). `model_name` equals `provider_family` in all collected rows, so per-model-version
tracking was not realized in the data.

Databases: `data/dev_inference.db` (default) and `data/prod_inference.db` (`--prod`),
both git-ignored. The collected production data is archived in the Google Drive bulk
backup and staged for analysis under `analysis/data/`.

### Environment variables

```env
OBS_WEBSOCKET_HOST=localhost
OBS_WEBSOCKET_PORT=4455
OBS_WEBSOCKET_PASSWORD=***

GEMINI_API_KEY=AIza...
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-...
# LOCAL_MODEL=qwen2.5vl:7b  (optional; or use --local-model)
```

Config lives in `~/.config/ai-tells-time/.env` on the runtime machine (see
`ENVIRONMENT.md`).

## Development Workflow

The stream is permanently off, so the old two-tier workflow (feature → `dev` → promote
to `main`, because `main` rode a live broadcast) is **retired**:

1. Branch from `main`: `git checkout -b feature/your-thing origin/main`
2. `uv sync --all-packages && uv run pytest`
3. Push, open a PR against `main`, merge after review.

The `dev` branch is retired and no longer updated. The GitHub Actions deploy workflow
(which syncs a Mac Mini self-hosted runner on pushes to `main`) is vestigial — the Mac
Mini no longer streams; treat its failures as noise. Disabling it is a separate cleanup
decision.

The stream runtime code is preserved but not actively developed; the active development
area is `analysis/`.

## Repository Layout

```
ai-tells-time/
├── main.py                  # stream orchestration loop (historical runtime)
├── src/                     # capture, inference providers, database, stats export
├── scripts/                 # utility scripts (record/view/clear inference results)
├── obs-assets/              # OBS overlays + browser-source charts (historical)
├── analysis/                # ACTIVE: data analysis plan + ingest tooling
│   ├── PLAN.md              # analysis plan of record
│   ├── README.md            # data-store rules
│   ├── ingest.py            # backup -> validated working copies + manifest
│   └── data/                # git-ignored: DBs, image archive, reports
├── tests/                   # pytest suite for the runtime
├── hooks/                   # optional git hooks (pre-commit/pre-push)
└── .github/workflows/       # CI tests; vestigial Mac Mini deployment
```