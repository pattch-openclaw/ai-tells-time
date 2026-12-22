# AI Tells Time - Status

## Stream: permanently turned down

The live stream ran from early August through late October 2026 and has been permanently
turned down. Motivation: OpenAI no longer offers the vision model (`gpt-4o-mini`) the
pipeline depended on. The runtime is preserved as-is for reference and reproduction; it
is no longer deployed anywhere.

## Active phase: data analysis

The project now centers on the collected dataset (~110k clock frames, 53,366 scored
inferences across four vision models). Goals:

1. Thorough model comparison — standard ML accuracy measures, plus a per-model and
   overall clock-face accuracy heatmap (per-minute bins, smoothed)
2. Training task-specific models (classical CV, small CNN, ViT, fine-tuned open-weight
   VLM) to demonstrate that low-value off-the-shelf models can be beaten easily
3. Compute cycles / power draw comparison after the training work

Plan of record: `analysis/PLAN.md`. Data: `prod_inference.db` + `dev_inference.db`
re-integrated (data re-integration in `analysis/PLAN.md`) — after the Aug 30 outage the script accidentally recorded
Sep 5 → Oct 26 to the dev DB — plus the image archive, staged under `analysis/data/`.

## Retired

- Two-tier `dev` → `main` workflow (the sandbox existed to protect the livestream).
  Work now branches from `main` and PRs directly to `main`.
- Mac Mini deployment (the self-hosted runner no longer streams; the deploy workflow
  is vestigial and can be disabled).