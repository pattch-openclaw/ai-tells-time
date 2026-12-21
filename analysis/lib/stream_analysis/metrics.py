"""Shared metric definitions (PLAN.md §4.1).

Everything a workstream needs to compute the same numbers the same way:

* ``circular_signed_error`` — signed error on the 12-hour clock face, in
  minutes, wrapped to (-360, +360]. The stored ``guessed_offset_minutes`` is
  an *absolute* offset; the signed value must be recomputed from parsed vs
  reference time and treated circularly (a guess of 11:58 against a true
  12:02 is -4 min, not +716).
* ``accuracy_flag`` — within ±5 minutes (the stream's ``is_accurate`` rule).
* ``wilson_interval`` — Wilson score confidence interval for a proportion.

Failure rows (``inference_failure = 1``) carry no parsed time and are excluded
from error statistics; callers decide whether to count them separately.
"""

from __future__ import annotations

import math
from datetime import timedelta

import pandas as pd

#: The stream's accuracy rule: guess within ±5 minutes of reference.
ACCURACY_TOLERANCE_MIN = 5

#: Minutes on a 12-hour clock face.
CLOCK_FACE_MINUTES = 720


def circular_signed_error_minutes(
    parsed_time: pd.Series | pd.DataFrame,
    reference_time: pd.Series | pd.DataFrame,
) -> pd.Series:
    """Signed error in minutes on the 12-hour clock face, wrapped to (-360, +360].

    Accepts either two timestamp Series/DataFrames or a DataFrame with
    ``parsed_time`` and ``reference_time`` columns. NaT inputs yield NaN.

    The raw difference is taken modulo the 720-minute clock face and shifted
    into (-360, +360], so e.g. a guess of 11:58 against a true 12:02 gives
    -4 minutes rather than +716.
    """
    if isinstance(parsed_time, pd.DataFrame):
        parsed_time = parsed_time["parsed_time"]
        reference_time = reference_time["reference_time"]

    raw = (parsed_time - reference_time).dt.total_seconds() / 60.0
    wrapped = (raw + CLOCK_FACE_MINUTES / 2) % CLOCK_FACE_MINUTES - CLOCK_FACE_MINUTES / 2
    return wrapped.where(parsed_time.notna())


def accuracy_flag(
    signed_error_minutes: pd.Series,
    tolerance_min: float = ACCURACY_TOLERANCE_MIN,
) -> pd.Series:
    """±tolerance-minute accuracy flag (NaN error → NaN flag)."""
    return (signed_error_minutes.abs() <= tolerance_min).where(signed_error_minutes.notna())


def wilson_interval(
    successes: int | float,
    n: int | float,
    z: float = 1.959963984540054,  # 95% two-sided
) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion.

    Returns (low, high); (0.0, 1.0)-ish degenerate cases are handled by the
    formula itself. ``n == 0`` returns (nan, nan).
    """
    if n <= 0:
        return math.nan, math.nan
    p = successes / n
    z2 = z * z
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    margin = (z / denom) * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    return max(0.0, centre - margin), min(1.0, centre + margin)


def offset_stats(signed_error_minutes: pd.Series) -> dict[str, float]:
    """Summary statistics over circular signed errors (NaNs dropped).

    Keys: n, mean_abs, median_abs, p90_abs, within_1min, within_2min,
    within_5min. All rates are fractions of non-NaN rows.
    """
    e = signed_error_minutes.dropna()
    n = len(e)
    if n == 0:
        return {k: math.nan for k in
                ("n", "mean_abs", "median_abs", "p90_abs",
                 "within_1min", "within_2min", "within_5min")} | {"n": 0}
    a = e.abs()
    return {
        "n": n,
        "mean_abs": float(a.mean()),
        "median_abs": float(a.median()),
        "p90_abs": float(a.quantile(0.90)),
        "within_1min": float((a <= 1).mean()),
        "within_2min": float((a <= 2).mean()),
        "within_5min": float((a <= ACCURACY_TOLERANCE_MIN).mean()),
    }


def pst(t: pd.Series | pd.DatetimeIndex) -> pd.Series | pd.DatetimeIndex:
    """Convert UTC timestamps to America/Los_Angeles (stream-local display time).

    Storage is always UTC; PST/PDT is only for presentation and hour-of-day
    bucketing (analysis/PLAN.md §3, failure-taxonomy workstream).
    """
    if isinstance(t, pd.DatetimeIndex):
        return t.tz_convert("America/Los_Angeles")
    return t.dt.tz_convert("America/Los_Angeles")


def minutes_since_midnight_pst(t: pd.Series) -> pd.Series:
    """Minute-of-day in stream-local time (0..1439), for hour-of-day analysis."""
    local = pst(t)
    return local.dt.hour * 60 + local.dt.minute


# --------------------------------------------------------------------------
# Frame-level helpers: partition and summarize a dataset by these metrics
# --------------------------------------------------------------------------

def successes(df: pd.DataFrame) -> pd.DataFrame:
    """Rows with a successful inference (failure flag off)."""
    return df[df["inference_failure"] == 0]


def failures(df: pd.DataFrame) -> pd.DataFrame:
    """Rows flagged as inference failures."""
    return df[df["inference_failure"] == 1]


def with_signed_error(df: pd.DataFrame) -> pd.DataFrame:
    """Add a ``signed_error`` column: circular signed error in minutes.

    NaN for failure rows (no parsed time). Uses :func:`circular_signed_error_minutes`
    so every workstream computes it identically.
    """
    out = df.copy()
    out["signed_error"] = circular_signed_error_minutes(
        out["parsed_time"], out["reference_system_time"])
    return out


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
        stats = offset_stats(grp["signed_error"])
        stats["provider_family"] = provider
        rows.append(stats)
    return pd.DataFrame(rows).set_index("provider_family")
