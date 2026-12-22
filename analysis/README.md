# AI Tells Time — Data Analysis

Retrospective analysis of the inference data collected during the live stream.

## Data layout (all under `data/`, git-ignored)

```
analysis/
  data/
    backup/        # raw copies from the Google Drive backup (read-only, never modified)
                   #   dev_inference.db, prod_inference.db, images.zip
    ingest/        # validated working copies produced by ingest.py
    images/        # unzipped clock captures (optional)
  lib/stream_analysis/  # shared library: paths.py, loader.py, db_writer.py,
                       #   metrics.py, plotting.py, reporting.py
  experiments/     # one directory per workstream (run.py + notes.md)
  reports/         # generated markdown + PNG charts (committed, shareable)
  ingest.py        # copy + validate backup into data/ingest/
```

The working format is **scripts + shared library, not notebooks** — see PLAN.md §4.1 for
the full rationale and layout rules. A notebook export of the finished experiments is an
optional end-stage rendering step.

Rules:
- `data/backup/` is the untouched backup — analysis scripts only ever read from `data/ingest/`.
- **Analysis scope (revised 2026-12-15): `prod_inference.db` + `dev_inference.db`,
  re-integrated — see `analysis/PLAN.md`, "Data re-integration".** After the Aug 30 outage the script was
  restarted writing to the dev DB in error, so dev holds real stream data for
  Sep 5 – Oct 26. Only the four main providers (local/gemini/openai/claude) are
  integrated; test providers are excluded.
  Google Drive backup DBs were removed from the local store (not needed).
- Known data gaps are real, not backup omissions: the inference script crashed
  at points and was not resurrected — e.g. a ~35 h recording outage on Aug 6-7
  2026 (images exist, results were never written) and a full stream outage
  Aug 30 – Sep 5 2026. There is no data to recover for those periods.

## Usage

The analysis package is a member of the repo's **uv workspace** (see the root
`pyproject.toml` / `SETUP.md`). One command installs everything — the root
pipeline package and this one — into a single `.venv` at the repo root, with
versions pinned by the root `uv.lock`:

```bash
# one-time setup (from the repo root)
uv sync --all-packages

# ingest the backup (after placing files in analysis/data/backup/)
uv run python analysis/ingest.py

# one-off: re-integrate and export the canonical DB (dry run by default;
# --write performs the export to analysis/data/ingest/canonical_inference.db)
uv run python -m experiments.reintegration.run --write   # from analysis/

# run a workstream experiment (from the analysis/ directory)
uv run python -m experiments.reintegration.run

# or run everything in order, fail-fast (PLAN.md §5), from the repo root.
# The runner first ensures the canonical DB exists: it reuses the export when
# one is present and readable, and exports it from the source DBs when it is
# missing (--write). Experiments never create it themselves — db.connect()
# refuses to open a union of the sources.
uv run python analysis/run_all.py --write
```

Because the workspace install puts `stream_analysis` and the repo's `src`
package on the venv's path, experiment scripts import them normally — no
`sys.path` manipulation anywhere. Dependencies are declared in
`analysis/pyproject.toml` and pinned in `uv.lock` (`uv lock` regenerates the
lockfile; never hand-edit it).

Generated reports and charts land in `analysis/reports/` and are committed.
Matplotlib's config dir is redirected to `analysis/.mplconfig/` (git-ignored)
via `MPLCONFIGDIR` because the host's `~/.config` is not writable.