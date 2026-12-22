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
- `ai-tells-analysis` — the analysis package (`analysis/src/ai_tells_analysis/`)

Rules:

- **Setup / dependency changes:** `uv sync --all-packages` from the repo root. There is one
  `.venv` at the root (uv-managed; see `.venv/pyvenv.cfg`). Do not create per-subproject
  venvs or use bare `python -m venv`.
- **Running anything:** `uv run ...` from the repo root, e.g.
  `uv run python analysis/run_all.py`, `uv run pytest`.
- **Dependencies are declared in `pyproject.toml`, pinned in `uv.lock`.** Both are committed.
  If you add or change a dependency, run `uv lock` and commit the regenerated `uv.lock` in
  the same change — the `hooks/pre-commit` hook enforces this. Never hand-edit `uv.lock`.
- **Imports need no path hacks.** The workspace install puts both `ai_tells_analysis` and the
  root `src` package on the venv path, so `from ai_tells_analysis import db` and
  `from src.database import Database` work from anywhere. Do **not** add `sys.path.insert`
  or `PYTHONPATH` manipulation — that was explicitly removed in review (PR #56) as an unclear
  import hack. If a new package needs to be importable, add it as a workspace member instead.

## Reuse existing machinery — do not re-implement

These exist; reach for them before writing anything new:

| Need | Use | Not |
|---|---|---|
| SQLite connection / `inference_results` schema + indexes | `src.database.Database` (root) | hand-rolled `sqlite3.connect` + `CREATE TABLE` |
| Canonical re-integrated dataset (read) | `ai_tells_analysis.db.connect()` → read-only SQLite over the canonical DB | re-unioning prod+dev per script |
| The canonical DB itself | `analysis/data/ingest/canonical_inference.db`, produced once by the re-integration export (`--write`) | re-running re-integration in every experiment |
| Reading rows into DataFrames | `ai_tells_analysis.loader` (`rows()`, `source_rows()`) | any SQL outside `db.py` |
| Pandas slicing / derived frames | `ai_tells_analysis.data` | aggregate SQL, ad-hoc DataFrame surgery per workstream |
| Circular signed error, ±5-min accuracy, Wilson CI | `ai_tells_analysis.metrics` | recomputing per workstream |
| Chart styling / save-to-reports | `ai_tells_analysis.plotting` | per-script matplotlib config |
| Markdown report generation | `ai_tells_analysis.reporting` (`Report` builder, mdformat-normalized) | accumulating markdown lines as strings |

### Data access: rows are loaded, everything else is pandas (decided in PR #63)

The layering is **experiments → data layer (`data.py`) → loader (`loader.py`) → rows**.
SQL exists in exactly two places in the analysis package:

- `db.py` — connections, and the one-off canonical export, which must express the prod+dev
  union in SQL (an ATTACH + UNION ALL). This is the only place a query describes *set*
  operations across databases.
- `loader.py` — two row reads (`rows()`, `source_rows()`), whose only job is to hand back
  rows with predictable columns and tz-aware UTC timestamps.

**Everything that counts, groups, joins, filters, or compares is a pandas operation on those
frames, in `data.py`.** No experiment script contains SQL; no loader function contains an
aggregate. If you need a new question answered, add a pandas function to `data.py` — do not
add a query.

Why this was decided, so it does not get relitigated: the first version of `loader.py`
(PR #60/#63's initial revision) exposed nine functions that were really *queries* —
`GROUP BY` aggregates, a `LAG() OVER (PARTITION BY ...)` window function over `julianday()`
arithmetic, `HAVING` clauses, `COUNT(CASE WHEN ...)`. Three consequences showed up in review:

- **It duplicated the layer above it.** `provider_counts()` (SQL) and `data.provider_summary()`
  (pandas) computed the same thing; `loader.gaps()` fed `data.collapse_gaps()`. The boundary
  was already collapsing at both ends.
- **The SQL was less accurate.** `julianday()` has ~1e-9 day resolution, so gap durations
  drifted ~0.8 ms over a multi-day span. `Series.diff()` on timestamps is exact to the stored
  microsecond — pandas was both faster and more correct here.
- **It forced an exception that broke the rule.** `experiments/reintegration/run.py` carried
  13 SQL expressions of its own because it inspects the *source* DBs, which the canonical
  loader cannot reach by design. "The loader is where SQL lives" was never actually true.

Two functions were dead code (`provider_counts`, `raw_counts` — no callers outside their own
tests). Deleting them was part of the same change.

**Corollary — the canonical DB has no create-on-connect affordance.** `db.connect()` opens the
exported artifact read-only and raises `FileNotFoundError` when it is missing; it never
re-derives a union of the sources, not even temporarily. Creating or reusing that artifact is
the *caller's* responsibility, done before any connection opens. A connection that silently
rebuilt the union would mask a missing or stale export.

The runner owns that step: `analysis/run_all.py` calls `ensure_canonical_db()` before any
experiment runs (reuse a readable export as-is; rebuild from the sources only with `--write`;
report and defer when the sources are missing). That lands with PR #61 — on `main` today,
export the artifact yourself first:

```bash
uv run python -m experiments.reintegration.run --write   # from analysis/
uv run python analysis/run_all.py
```

Note the boundary this leaves: `db._source_rows()` still exists for the re-integration
workstream, which characterizes the sources *before* the export exists. It returns a
connection, and `loader.source_rows()` is the only sanctioned way to turn it into a DataFrame.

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
  imports from `ai_tells_analysis` only (no cross-experiment imports), and is idempotent:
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
