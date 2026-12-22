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

Statistical estimation defers to ``scipy.stats`` rather than being recomputed
here: a hand-rolled binomial interval is easy to get subtly wrong, and the
distribution library is already tested against published reference values. What
stays local is only what scipy does not have — the circular clock-face wrap.
"""

from __future__ import annotations

import math

import pandas as pd
from scipy import stats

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
    confidence: float = 0.95,
) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion.

    Delegates to :func:`scipy.stats.binomtest`, whose ``wilson`` method is the
    reference implementation. Wilson rather than the normal approximation
    because these proportions cluster near 0 and 1 (a provider at 4% or 96%),
    where ``p ± z·sqrt(p(1-p)/n)`` goes negative and under-covers: for 0/10 it
    reports (-0.07, 0.07), while Wilson gives the honest (0.0, 0.28).

    Returns (low, high); ``n <= 0`` yields (nan, nan).
    """
    if n <= 0:
        return math.nan, math.nan
    ci = stats.binomtest(int(successes), int(n)).proportion_ci(
        confidence_level=confidence, method="wilson")
    return float(ci.low), float(ci.high)


#: Tolerance thresholds reported by :func:`offset_stats`, in minutes.
ERROR_BUCKETS_MIN = (1, 2, ACCURACY_TOLERANCE_MIN)


def offset_stats(signed_error_minutes: pd.Series) -> dict[str, float]:
    """Summary statistics over circular signed errors (NaNs dropped).

    Keys: n, mean_abs, median_abs, p90_abs, and ``within_Nmin`` for each
    threshold in :data:`ERROR_BUCKETS_MIN`. All rates are fractions of non-NaN
    rows. An empty input yields n=0 with NaN statistics.
    """
    a = signed_error_minutes.dropna().abs()
    stats_out: dict[str, float] = {
        "n": int(len(a)),
        "mean_abs": float(a.mean()) if len(a) else math.nan,
        "median_abs": float(a.median()) if len(a) else math.nan,
        "p90_abs": float(a.quantile(0.90)) if len(a) else math.nan,
    }
    for tol in ERROR_BUCKETS_MIN:
        stats_out[f"within_{tol}min"] = (
            float((a <= tol).mean()) if len(a) else math.nan)
    return stats_out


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
    """Circular-error summary per provider (mean/median/p90 |error|, within-1/2/5-min).

    Vectorized over the grouped frame rather than looped per provider: the same
    numbers, computed with pandas aggregations.
    """
    ok = with_signed_error(successes(df))
    abs_err = ok.assign(abs_error=ok["signed_error"].abs())
    grouped = abs_err.groupby("provider_family")["abs_error"]

    out = pd.DataFrame({
        "n": grouped.size(),
        "mean_abs": grouped.mean(),
        "median_abs": grouped.median(),
        "p90_abs": grouped.quantile(0.90),
    })
    for tol in ERROR_BUCKETS_MIN:
        out[f"within_{tol}min"] = abs_err.assign(
            hit=abs_err["signed_error"].abs() <= tol
        ).groupby("provider_family")["hit"].mean()
    return out
