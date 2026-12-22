# AGENTS.md — guidance for AI coding agents working in this repo

This file tells a future agent session (human or AI) how this project is structured and
which existing machinery to reuse instead of re-implementing. Read it before writing code.

## What this project is now

The live stream ran Aug–Oct 2026 and has been **permanently turned down**. The runtime
(`main.py`, `src/`, `scripts/`) is preserved for reference and reproduction but is not
actively developed. **Active development is the retrospective data analysis under
`analysis/`** — plan of record: `analysis/PLAN.md`; data-store rules: `analysis/README.md`.

If you are asked to "do more analysis," start by reading `analysis/PLAN.md` §3 (workstreams)
and §5 (execution order). Do not invent a new analysis structure; the workstream numbering
and ordering are deliberate and reviewed.

## Environment: uv workspace, one lockfile, one venv

The repo is a **uv workspace** with two members:

- `ai-tells-time` — the root pipeline package (`src/`, `main.py`)
- `stream-analysis` — the analysis package (`analysis/lib/stream_analysis/`)

Rules:

- **Setup / dependency changes:** `uv sync --all-packages` from the repo root. There is one
  `.venv` at the root (uv-managed; see `.venv/pyvenv.cfg`). Do not create per-subproject
  venvs or use bare `python -m venv`.
- **Running anything:** `uv run ...` from the repo root, e.g.
  `uv run python analysis/run_all.py`, `uv run pytest`.
- **Dependencies are declared in `pyproject.toml`, pinned in `uv.lock`.** Both are committed.
  If you add or change a dependency, run `uv lock` and commit the regenerated `uv.lock` in
  the same change — the `hooks/pre-commit` hook enforces this. Never hand-edit `uv.lock`.
- **Imports need no path hacks.** The workspace install puts both `stream_analysis` and the
  root `src` package on the venv path, so `from stream_analysis import db` and
  `from src.database import Database` work from anywhere. Do **not** add `sys.path.insert`
  or `PYTHONPATH` manipulation — that was explicitly removed in review (PR #56) as an unclear
  import hack. If a new package needs to be importable, add it as a workspace member instead.

## Reuse existing machinery — do not re-implement

These exist; reach for them before writing anything new:

| Need | Use | Not |
|---|---|---|
| SQLite connection / `inference_results` schema + indexes | `src.database.Database` (root) | hand-rolled `sqlite3.connect` + `CREATE TABLE` |
| Canonical re-integrated dataset (read) | `stream_analysis.loader.connect()` → read-only SQLite over the canonical DB | re-unioning prod+dev per script |
| The canonical DB itself | `analysis/data/ingest/canonical_inference.db`, produced once by `stream_analysis.db_writer.export_canonical_db()` (`--write`) | re-running re-integration in every experiment |
| Where paths and scope constants live | `stream_analysis.paths` | hard-coded paths in an experiment |
| Reading rows, and basic slices of them | `stream_analysis.loader` (`rows()`, `source_rows()`, counts/gaps/integrity) | inline SQL or ad-hoc DataFrame surgery per workstream |
| Building the canonical artifact | `stream_analysis.db_writer` — the only module that writes | writing from an experiment |
| Circular signed error, ±5-min accuracy, Wilson CI | `stream_analysis.metrics` | recomputing per workstream |
| Chart styling / save-to-reports | `stream_analysis.plotting` | per-script matplotlib config |
| Markdown report generation | `stream_analysis.reporting` (`Report` builder, mdformat-normalized) | accumulating markdown lines as strings |

The layering is deliberate: **experiments → loader → rows**. An experiment script contains
no SQL. SQL appears in exactly two places — `loader`'s row reads and `db_writer`'s one-off
export, which must express the prod+dev union in SQL (an ATTACH + UNION ALL). Everything
derived is pandas: basic slices (counts, gaps, duplicate and integrity checks) live in
`loader`, and anything that computes a number about the stream's behaviour (error statistics,
accuracy rates, confidence intervals) lives in `metrics`. If you need a new question answered,
add a pandas function — do not add a query.

## Data layout (all under `analysis/data/`, git-ignored)

- `backup/` — untouched copies from the Drive backup. **Read-only; never modify.**
- `ingest/` — validated working copies (`prod_inference.db`, `dev_inference.db`) plus the
  one-off `canonical_inference.db` export and `manifest.json`.
- `images/` — optionally unzipped clock captures (the zip is ~21 GB; extract selectively).

Analysis scope: the four main providers only (`local`, `gemini`, `openai`, `claude`). The
stray Aug 6 manual-test row is excluded by the canonical filter. Known data gaps are real
(script crashes, not backup omissions) — see `analysis/PLAN.md` §1.

## Analysis conventions

- **Never put workstream numbers (`ws0_`, `WS1`, …) in source files, module paths, or
  code comments.** They are plan-scaffolding labels that go stale the moment the plan is
  finalized; a directory or comment should say what the code *does* ("data re-integration",
  "data quality"), not its slot in a sequence. Plans (`analysis/PLAN.md`) may and should
  refer to workstreams by number *and* name; source must use names only. (Reviewed: the
  `ws0_reintegration/` directory was renamed to `reintegration/` for exactly this reason.)
- **Workstream execution order** (plan-level, in `analysis/PLAN.md`): re-integration →
  data quality → image outlier gate → leaderboard → error structure → failure taxonomy →
  temporal effects → frame-level analysis (optional). The outlier gate runs *before* any
  analysis result is computed — no workstream runs on an unscreened corpus.
- Each workstream lives in `analysis/experiments/<name>/` as `run.py` + `notes.md`,
  imports from `stream_analysis` only (no cross-experiment imports), and is idempotent:
  re-running regenerates its outputs deterministically from `data/ingest/`. Report files
  under `analysis/reports/` are named for their content (`reintegration.md`,
  `data_quality.md`), not by workstream number.
- Reports and charts are written to `analysis/reports/` and **committed** so results are
  shareable without running anything (file names describe content, not workstream numbers). Keep reports terse — state each check's result in one
  line and expand only when something is wrong (reviewed in PR #56).
- Timestamps: UTC for storage, PST (`America/Los_Angeles`) for stream-local display.
- `guessed_offset_minutes` is an **absolute** offset; signed error must be recomputed
  circularly from `parsed_time` vs `reference_system_time` (12-hour clock face). Use
  `metrics.circular_signed_error_minutes`, not the stored column.

## Testing

- Runtime tests: `uv run pytest` (root `tests/`, needs no OBS).
- Analysis library tests: `analysis/tests/` — run with
  `cd analysis && uv run pytest tests/ -q`. They build synthetic prod/dev DBs in a tmp dir,
  so they never touch the real dataset or the image archive.
- After changing anything that generates reports, verify idempotence: run twice and confirm
  `git status` is clean (byte-identical regeneration). Nondeterministic ordering in SQL
  (`ORDER BY` on equal-count groups) has bitten this project before — always add tiebreakers.

## Matplotlib note

The host's `~/.config` may not be writable. If matplotlib complains about its config dir,
set `MPLCONFIGDIR` to a writable path inside the repo (e.g. `analysis/.mplconfig/`, which is
git-ignored) rather than changing global state.

## Git workflow

Branch from `main`, PR to `main` (the old two-tier `dev` → `main` workflow is retired).
See `CONTRIBUTING.md`. Optional hooks in `hooks/` enforce lockfile freshness and tests.
