"""Data layer: pandas slicing over the loader's DataFrames (layer 2).

Experiments ask questions of *this* module, never of SQL. Functions take the
DataFrames produced by :mod:`ai_tells_analysis.loader` and return sliced /
derived frames or plain Python scalars. No SQL here — if a question needs new
data, add a loader function first, then slice it here.

Conventions:
- Timestamps are tz-aware UTC (as the loader returns them).
- "Success" rows are ``inference_failure == 0``; failures are excluded from
  error statistics (they carry no parsed time).
- Circular signed error and accuracy flags come from :mod:`ai_tells_analysis.metrics`.
"""

from __future__ import annotations

import pandas as pd

from . import metrics


# --------------------------------------------------------------------------
# Row-level derivations
# --------------------------------------------------------------------------

def with_signed_error(df: pd.DataFrame) -> pd.DataFrame:
    """Add a ``signed_error`` column: circular signed error in minutes.

    NaN for failure rows (no parsed time). Uses the shared metric definition
    so every workstream computes it identically.
    """
    out = df.copy()
    out["signed_error"] = metrics.circular_signed_error_minutes(out["parsed_time"], out["reference_system_time"])
    return out


def successes(df: pd.DataFrame) -> pd.DataFrame:
    """Rows with a successful inference (failure flag off)."""
    return df[df["inference_failure"] == 0]


def failures(df: pd.DataFrame) -> pd.DataFrame:
    """Rows flagged as inference failures."""
    return df[df["inference_failure"] == 1]


# --------------------------------------------------------------------------
# Coverage / cadence
# --------------------------------------------------------------------------

def daily_pivot(daily: pd.DataFrame, providers: list[str]) -> pd.DataFrame:
    """Wide day × provider count frame (missing combos filled with 0)."""
    pivot = daily.pivot(index="day", columns="provider_family", values="n")
    pivot = pivot.reindex(columns=providers).fillna(0).astype(int)
    return pivot


def short_days(pivot: pd.DataFrame, expected: dict[str, int],
               large_gap_ratio: float = 0.7) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split below-cadence days into (large-gap days, near-full days).

    A day is a *large gap* if any provider fell below ``large_gap_ratio`` of its
    expectation; otherwise it is *near-full* (a handful of missed minutes).
    Returns two frames indexed by day with the same columns as ``pivot``.
    """
    exp = pd.Series(expected).reindex(pivot.columns)
    ratio = pivot.div(exp, axis=1)
    below = pivot.lt(exp, axis=1).any(axis=1)
    large = pivot[below & ratio.min(axis=1).lt(large_gap_ratio)]
    near_full = pivot[below & ~pivot.index.isin(large.index)]
    return large, near_full


def worst_miss(near_full: pd.DataFrame, expected: dict[str, int]) -> tuple[int, str, str] | None:
    """Largest single shortfall among near-full days: (rows, provider, day)."""
    if near_full.empty:
        return None
    exp = pd.Series(expected).reindex(near_full.columns)
    gap = (exp - near_full)
    stacked = gap.stack()
    (day, provider), value = stacked.idxmax(), int(stacked.max())
    return value, str(provider), str(day.date())


# --------------------------------------------------------------------------
# Gaps
# --------------------------------------------------------------------------

def collapse_gaps(gaps: pd.DataFrame) -> pd.DataFrame:
    """Collapse per-provider rows of the same outage into one row per gap.

    Input: loader.gaps() output (one row per provider per gap). Output: one row
    per distinct gap window with ``start``, ``end``, ``minutes`` (max), and
    ``providers`` (count of providers affected). Gaps are grouped by their
    *end* timestamp — an outage ends when recording resumes, which is shared
    across providers even though each provider's last pre-outage row differs by
    seconds. Grouping on the start would split one outage into several rows.
    """
    if gaps.empty:
        return pd.DataFrame(columns=["start", "end", "minutes", "providers"])
    g = gaps.copy()
    out = (g.groupby("gap_end")
            .agg(start=("gap_start", "min"), end=("gap_end", "max"),
                 minutes=("gap_minutes", "max"), providers=("provider_family", "nunique"))
            .reset_index(drop=True))
    return out.sort_values("minutes", ascending=False).reset_index(drop=True)


# --------------------------------------------------------------------------
# Per-provider summaries
# --------------------------------------------------------------------------

def provider_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Per-provider n / failures / accuracy over success rows.

    Accuracy is the share of *successful* rows within ±5 min (failures carry no
    parsed time and are excluded, matching the stream's own is_accurate rule).
    """
    ok = successes(df)
    grouped = ok.groupby("provider_family")
    out = pd.DataFrame({
        "n_success": grouped.size(),
        "accuracy": grouped["is_accurate"].mean(),
    })
    fails = failures(df).groupby("provider_family").size()
    out["failures"] = fails.reindex(out.index).fillna(0).astype(int)
    out["n"] = out["n_success"] + out["failures"]
    return out.sort_values("n", ascending=False)


def error_stats_by_provider(df: pd.DataFrame) -> pd.DataFrame:
    """Circular-error summary per provider (mean/median/p90 |error|, within-1/2/5-min)."""
    ok = with_signed_error(successes(df))
    rows = []
    for provider, grp in ok.groupby("provider_family"):
        stats = metrics.offset_stats(grp["signed_error"])
        stats["provider_family"] = provider
        rows.append(stats)
    return pd.DataFrame(rows).set_index("provider_family")


# --------------------------------------------------------------------------
# Image references
# --------------------------------------------------------------------------

def referenced_frames(df: pd.DataFrame) -> set[str]:
    """Distinct frame filenames referenced by the dataset."""
    return set(df["captured_image_filename"].dropna().unique())


def archive_membership(referenced: set[str], archived: set[str]) -> dict[str, set[str]]:
    """Compare referenced frames against the archive's PNG basenames.

    Returns {"missing": referenced-but-not-archived, "unreferenced":
    archived-but-never-referenced}.
    """
    return {"missing": referenced - archived, "unreferenced": archived - referenced}


# --------------------------------------------------------------------------
# Degenerate-frame screen
# --------------------------------------------------------------------------

DEGENERATE_THRESHOLDS = {
    "std_lt": 10.0,          # near-uniform luminance
    "frac_extreme_gt": 0.9,  # >90% of pixels blown out or crushed
    "mean_lt": 20.0,         # effectively black frame
    "mean_gt": 235.0,        # effectively white frame
}


def degenerate_frames(fstats: pd.DataFrame,
                      thresholds: dict[str, float] | None = None) -> pd.DataFrame:
    """Frames whose luminance stats indicate a degenerate capture.

    ``fstats`` columns: frame, mean, std, frac_white, frac_black (as cached by
    the data-quality workstream's scan). Thresholds default to
:data:`DEGENERATE_THRESHOLDS`.
    """
    t = thresholds or DEGENERATE_THRESHOLDS
    return fstats[
        (fstats["std"] < t["std_lt"])
        | (fstats["frac_white"] > t["frac_extreme_gt"])
        | (fstats["frac_black"] > t["frac_extreme_gt"])
        | (fstats["mean"] < t["mean_lt"])
        | (fstats["mean"] > t["mean_gt"])
    ]


def invalid_rows(df: pd.DataFrame, fstats: pd.DataFrame,
                 thresholds: dict[str, float] | None = None) -> pd.DataFrame:
    """Dataset rows whose referenced frame is degenerate — these are invalid."""
    deg = degenerate_frames(fstats, thresholds)
    if deg.empty:
        return df.iloc[0:0]
    return df[df["captured_image_filename"].isin(set(deg["frame"]))]
