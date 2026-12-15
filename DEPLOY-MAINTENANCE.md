# Deployment & Maintenance (retired)

The stream ran on an Apple Silicon Mac Mini (M4) serving as both the application runtime
and a GitHub Actions self-hosted runner. That setup is **retired** — the stream has been
permanently turned down (see README.md).

Current state:

- The deploy workflow in `.github/workflows/` still triggers on pushes to `main`, but it
  is vestigial: there is nothing left to deploy to. If the runner is offline or the job
  fails, that is expected noise. Disabling the workflow is a separate cleanup decision.
- The collected data (production database, captured frames) is archived in the Google
  Drive bulk backup and staged for analysis under `analysis/data/` (see
  `analysis/README.md`).
- Historical notes (kept for reference): deployment pulled latest `main` on the Mac
  Mini, ran `uv sync`, and restarted the application. Production credentials
  (`~/.config/ai-tells-time/.env`) and the production database lived on that machine.