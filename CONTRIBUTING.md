# Contributing to ai-tells-time

> **AI agents:** read [`AGENTS.md`](AGENTS.md) first — it covers the uv workspace setup,
> which existing libraries to reuse (database, loader, data layer, metrics), and the
> analysis conventions that have been reviewed and settled.

## Where development happens

The stream has been permanently turned down, so the active development area is the data
analysis project under `analysis/` (plan: `analysis/PLAN.md`, data-store rules:
`analysis/README.md`).

The stream runtime (`main.py`, `src/`, `scripts/`) is preserved for reference and
reproduction. It is not actively developed; if you change it, don't break
reproducibility — but there is no longer a live broadcast to protect, so changes need
no stream-impact caveats.

## Workflow

1. Branch from `main`:
   ```bash
   git checkout -b feature/your-thing origin/main
   ```
2. Sync dependencies and run tests:
   ```bash
   uv sync --all-packages
   uv run pytest
   ```
3. Push and open a PR against `main`; merge after review.

The old `dev` branch sandbox is retired — do not branch from or merge into `dev`.

Optional git hooks (enforce lockfile freshness and tests before push):

```bash
cp hooks/pre-commit .git/hooks/pre-commit
cp hooks/pre-push .git/hooks/pre-push
chmod +x .git/hooks/pre-commit .git/hooks/pre-push
```

## Directory structure

```
ai-tells-time/
├── main.py                  # stream orchestration loop (historical runtime)
├── src/                     # capture, inference providers, database, stats export
├── scripts/                 # utility scripts (record/view/clear results)
├── obs-assets/              # OBS overlays + browser-source charts (historical)
├── analysis/                # ACTIVE: data analysis plan + ingest tooling
├── tests/                   # pytest suite for the runtime
├── hooks/                   # optional git hooks
├── pyproject.toml           # project dependencies (uv)
├── SETUP.md                 # environment setup
├── ENVIRONMENT.md           # environment variables reference
└── README.md                # project overview and goals
```

## Testing without OBS

The runtime's capture path requires OBS, but the analysis work does not. For runtime
testing, `uv run pytest` covers the database, inference parsing, capture, and script
helpers without a live OBS connection.