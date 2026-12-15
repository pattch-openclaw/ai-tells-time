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
    reports/       # generated analysis output
  ingest.py        # copy + validate backup into data/ingest/
  ...              # analysis scripts / notebooks (added as data is inspected)
```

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
uv pip install --python analysis/.venv/bin/python -r analysis/requirements.txt

# ingest the backup (after placing files in data/backup/)
analysis/.venv/bin/python analysis/ingest.py
```