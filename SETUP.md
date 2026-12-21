# AI Tells Time - Project Setup

**Note:** the stream has been permanently turned down. These instructions are kept for
reproducing the historical pipeline; active development is the data analysis project
under `analysis/`.

## Prerequisites

- Python 3.12+ (project pins to 3.12 via `.python-version`)
- OBS Studio with WebSocket plugin enabled
- OBS source named `Clock_Camera`

## Installation

The repository is a **uv workspace** with two members: the root pipeline package
(`ai-tells-time`) and the data-analysis package (`analysis/`, member
`ai-tells-analysis`). Both are installed into a single `.venv` at the repo root.

```bash
# Clone the repository
cd /Users/sam/Coding/ai-tells-time

# uv will automatically use the pinned Python version (3.12)
# Clean slate: remove old venv and lockfile
rm -rf .venv uv.lock

# Install all workspace members + their dependencies with uv
uv sync --all-packages
```

If you need to regenerate the lockfile:

```bash
uv lock
uv sync --all-packages
```

Run anything in the workspace with `uv run` from the repo root, e.g.
`uv run python analysis/run_all.py` or `uv run pytest`.

## Configuration

Create `~/.config/ai-tells-time/.env` with:

```env
OBS_WEBSOCKET_HOST=localhost
OBS_WEBSOCKET_PORT=4455
OBS_WEBSOCKET_PASSWORD=***
```

## OBS Setup

1. Enable WebSocket Server: OBS → Tools → WebSocket Server Settings → Enable
2. Set port: Default 4455 (update if different)
3. Create source named `Clock_Camera` (your camera source)
4. Create text source named `text_gpt` (for AI responses)

## Usage

### Capture a single clock image

```bash
uv run capture --resolution 640x360
```

This will:
1. Trigger screenshot from `Clock_Camera`
2. Save to the output directory with a timestamp
3. Return the path to the captured image

## Deployment (retired)

The project used to be deployed to a Mac Mini via GitHub Actions on pushes to `main`.
That setup is retired — the stream is off and there is nothing left to deploy. The
workflow file remains in the repo but is vestigial; treat its failures as noise.
For the current workflow (branch from `main`, PR to `main`), see CONTRIBUTING.md.
