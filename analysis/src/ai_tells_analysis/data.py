"""Data layer: slice loaded DataFrames with pandas (layer 2).

Everything above this module receives DataFrames from :mod:`ai_tells_analysis.loader`
and derives from them with pandas — no SQL, ever. This is the layer that answers
questions ("how many rows per provider?", "where are the gaps?"); the loader only
hands over the rows.

The split is deliberate: SQL appears nowhere here, so a question can be re-asked
by editing pandas rather than by rewriting a query string, and the same frame can
be sliced several ways without touching the database.
"""

from __future__ import annotations

import pandas as pd

from . import db


# --------------------------------------------------------------------------
# Canonical scope (the filter rules the one-off export applies)
# --------------------------------------------------------------------------

def in_canonical_scope(df: pd.DataFrame) -> pd.Series:
    """Boolean mask of rows the canonical dataset keeps.

    Mirrors the two rules :func:`ai_tells_analysis.db.export_canonical_db`
    applies when it writes the artifact: the provider must be one of the four
    main providers, and the row must reference a captured frame. Expressed here
    in pandas so the re-integration report can characterize the *sources* with
    the same rules the export uses, without re-implementing them in SQL.
    """
    return df["provider_family"].isin(db.MAIN_PROVIDERS) & df["captured_image_filename"].notna()


def canonical(df: pd.DataFrame) -> pd.DataFrame:
    """The rows of ``df`` that the canonical filter would keep."""
    return df[in_canonical_scope(df)]


def drop_reasons(df: pd.DataFrame) -> pd.Series:
    """Per-row explanation of why the canonical filter excludes it.

    Empty for kept rows; a semicolon-joined list of rules for dropped ones.
    Vectorized over ``df`` and returned as a Series aligned to its index, so it
    composes with any slice of the same frame.
    """
    in_scope = df["provider_family"].isin(db.MAIN_PROVIDERS)
    has_image = df["captured_image_filename"].notna()

    # Label with the provider name where the scope rule failed; "" elsewhere so
    # it never contributes to a kept row's reason list.
    bad_provider = pd.Series(
        [f"provider not in main four ({p})" if not ok else ""
         for p, ok in zip(df["provider_family"], in_scope)],
        index=df.index)
    no_image = pd.Series(
        ["no image reference (not a stream capture)" if pd.isna(img) else ""
         for img in df["captured_image_filename"]],
        index=df.index)

    reasons = ["; ".join(p for p in pair if p)
               for pair in zip(bad_provider, no_image)]
    return pd.Series(reasons, index=df.index)


# --------------------------------------------------------------------------
# Row accounting and per-provider summaries
# --------------------------------------------------------------------------

def provider_inventory(df: pd.DataFrame) -> pd.DataFrame:
    """Per-provider row counts, span, failures, and accuracy.

    Columns: provider_family, n, first_ts, last_ts, failures, accuracy —
    ordered by count descending, then provider name (a stable tiebreaker;
    equal-count providers must not reorder between runs).

    The span columns are formatted as ISO-8601 strings so the report renders the
    same instants the SQL version did; a datetime column would render with a
    space instead of the ``T`` separator.
    """
    out = (df.groupby("provider_family")
             .agg(n=("id", "size"),
                  first_ts=("reference_system_time", "min"),
                  last_ts=("reference_system_time", "max"),
                  failures=("inference_failure", "sum"),
                  accuracy=("is_accurate", "mean"))
             .reset_index()
             .sort_values(["n", "provider_family"], ascending=[False, True])
             .reset_index(drop=True))
    out["accuracy"] = out["accuracy"].round(4)
    for col in ("first_ts", "last_ts"):
        out[col] = out[col].dt.strftime("%Y-%m-%dT%H:%M:%S.%f") + "+00:00"
    return out


def daily_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Row counts per (day, provider), long format.

    Columns: day (naive midnight UTC timestamp), provider_family, n — ordered by
    day then provider.
    """
    days = df["reference_system_time"].dt.floor("D")
    return (df.assign(day=days)
              .groupby(["day", "provider_family"])
              .size()
              .rename("n")
              .reset_index()
              .sort_values(["day", "provider_family"])
              .reset_index(drop=True))


def failure_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Failed-inference counts per provider. Columns: provider_family, failures."""
    failed = df[df["inference_failure"] == 1]
    return (failed.groupby("provider_family")
                  .size()
                  .rename("failures")
                  .reset_index()
                  .sort_values(["failures", "provider_family"],
                               ascending=[False, True])
                  .reset_index(drop=True))


# --------------------------------------------------------------------------
# Integrity checks
# --------------------------------------------------------------------------

def duplicate_keys(df: pd.DataFrame) -> pd.DataFrame:
    """Rows whose (reference_system_time, provider_family) key appears more than once.

    Returns the offending rows (not just the keys), so a caller can inspect them.
    Empty when the key is unique, as it is by design in the canonical dataset.
    """
    dup = df.duplicated(["reference_system_time", "provider_family"], keep=False)
    return df[dup].sort_values(["reference_system_time", "provider_family"]).reset_index(drop=True)


def duplicate_images(df: pd.DataFrame) -> pd.DataFrame:
    """Rows whose (provider_family, captured_image_filename) key appears more than once.

    A capture is classified once per provider, so this key is unique by design:
    a repeat means the same provider inferred on the same image twice (e.g. a
    retry written alongside the original). Complements :func:`duplicate_keys`,
    which guards the (timestamp, provider) key instead.
    """
    dup = df.duplicated(["provider_family", "captured_image_filename"], keep=False)
    return (df[dup]
            .sort_values(["provider_family", "captured_image_filename"])
            .reset_index(drop=True))


def gaps(df: pd.DataFrame, min_minutes: float = 90.0) -> pd.DataFrame:
    """Gaps longer than ``min_minutes`` between consecutive rows of a provider.

    Columns: provider_family, gap_start, gap_end, gap_minutes — ordered by
    duration descending, then provider and start (stable tiebreakers).

    The interval comes from :meth:`pandas.Series.diff` on timestamps sorted per
    provider, which is exact to the stored microsecond; the SQL equivalent would
    go through ``julianday()`` float arithmetic and lose sub-millisecond precision.
    """
    ordered = df.sort_values(["provider_family", "reference_system_time"])
    ts = ordered["reference_system_time"]
    delta = ordered.groupby("provider_family")["reference_system_time"].diff()
    previous = ordered.groupby("provider_family")["reference_system_time"].shift(1)

    out = (ordered.assign(gap_start=previous, gap_end=ts,
                          gap_minutes=delta.dt.total_seconds() / 60.0))
    out = out[out["gap_minutes"] > min_minutes]
    return (out[["provider_family", "gap_start", "gap_end", "gap_minutes"]]
              .sort_values(["gap_minutes", "provider_family", "gap_start"],
                           ascending=[False, True, True])
              .reset_index(drop=True))


def integrity_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Single-row frame of dataset-level integrity counters.

    Columns: null_offsets (successful rows missing parsed_time/offset),
    accuracy_mismatches (is_accurate disagrees with |offset| <= 5).
    """
    ok = df["inference_failure"] == 0
    null_offsets = int((ok & (df["parsed_time"].isna()
                              | df["guessed_offset_minutes"].isna())).sum())
    mismatches = int((df["is_accurate"] != (df["guessed_offset_minutes"].abs() <= 5)).sum())
    return pd.DataFrame([{"null_offsets": null_offsets,
                          "accuracy_mismatches": mismatches}])


def timestamps_without_microseconds(df: pd.DataFrame) -> pd.DataFrame:
    """Rows whose stored timestamp string has no fractional-seconds part.

    The stored values are ISO-8601 text; sub-second-nonzero fractions are normal,
    but a whole-second value usually means the writer dropped microseconds
    (PLAN.md §2 flags five such rows). Returns the raw strings — parsing them
    first would erase exactly the property being checked.

    Columns: source_db, provider_family, ts_raw — ordered by ts_raw.
    """
    has_fraction = df["reference_system_time"].str.contains(r"T\d{2}:\d{2}:\d{2}\.",
                                                            regex=True)
    out = (df[~has_fraction][["source_db", "provider_family", "reference_system_time"]]
           .rename(columns={"reference_system_time": "ts_raw"})
           .sort_values("ts_raw")
           .reset_index(drop=True))
    return out.astype({"ts_raw": "string"})


def seam_overlap(prod: pd.DataFrame, dev: pd.DataFrame) -> int:
    """How many (timestamp, provider) keys appear in *both* source DBs.

    The prod and dev spans are disjoint, so this must be zero; a non-zero count
    means the two backups overlap and a plain union would double-count.
    """
    merged = prod.merge(dev, on=["reference_system_time", "provider_family"], how="inner")
    return len(merged)


def distinct_image_refs(df: pd.DataFrame) -> int:
    """How many distinct frames the dataset references."""
    return int(df["captured_image_filename"].nunique())
