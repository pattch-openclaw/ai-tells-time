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
  src/ai_tells_analysis/  # shared library: db.py, metrics.py, plotting.py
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
  re-integrated via WS0 (see PLAN.md).** After the Aug 30 outage the script was
  restarted writing to the dev DB in error, so dev holds real stream data for
  Sep 5 – Oct 26. Only the four main providers (local/gemini/openai/claude) are
  integrated; test providers are excluded.
  Google Drive backup DBs were removed from the local store (not needed).
- Known data gaps are real, not backup omissions: the inference script crashed
  at points and was not resurrected — e.g. a ~35 h recording outage on Aug 6-7
  2026 (images exist, results were never written) and a full stream outage
  Aug 30 – Sep 5 2026. There is no data to recover for those periods.

## Usage

```bash
# one-time setup
uv venv analysis/.venv --python 3.12
uv pip install --python analysis/.venv/bin/python -e analysis/ -e .

# ingest the backup (after placing files in data/backup/)
analysis/.venv/bin/python analysis/ingest.py

# one-off: re-integrate and export the canonical DB (dry run by default;
# --write performs the export to data/ingest/canonical_inference.db)
cd analysis && .venv/bin/python -m experiments.ws0_reintegration.run --write

# run a workstream experiment (from the analysis/ directory)
cd analysis && .venv/bin/python -m experiments.ws0_reintegration.run

# or run everything in order, fail-fast (PLAN.md §5)
analysis/.venv/bin/python analysis/run_all.py
```

The two editable installs (`-e analysis/` and `-e .`) put `ai_tells_analysis`
and the repo's `src` package on the venv's path, so experiment scripts import
them normally — no `sys.path` manipulation anywhere. `analysis/requirements.txt`
is kept for reference; the dependencies are declared in `analysis/pyproject.toml`.

Generated reports and charts land in `analysis/reports/` and are committed.
Matplotlib's config dir is redirected to `analysis/.mplconfig/` (git-ignored)
via `MPLCONFIGDIR` because the host's `~/.config` is not writable.