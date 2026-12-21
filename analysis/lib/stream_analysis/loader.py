"""Data loader: open the dataset, read rows, and slice them with pandas.

This is the module every experiment touches to get data. It owns three things,
in the order you meet them:

1. **Connections** — :func:`connect` opens the canonical artifact read-only;
   :func:`source_rows` reaches the pre-export source DBs.
2. **Row reads** — :func:`rows` and :func:`source_rows` hand back DataFrames.
3. **Basic slices** — counts, gaps, duplicate detection, integrity checks: all
   pandas operations on those frames.

What is deliberately *not* here: anything that computes a number about the
stream's behaviour (error statistics, accuracy rates, confidence intervals) —
that lives in :mod:`stream_analysis.metrics`. And nothing here writes; building
the canonical artifact is :mod:`stream_analysis.db_writer`'s job.

The rule this enforces: **data loaded after this point is always sliced with
pandas DataFrames.** SQL appears in only two places in the analysis package —
this module's row reads, and ``db_writer``'s one-off export, which must express
the union of the two source DBs in SQL (an ATTACH + UNION ALL). No query here
aggregates: a ``GROUP BY`` or window function is a pandas ``groupby`` or
``diff`` written above this layer instead.

Design rules:
- One function per question, named for the question ("rows", "gaps"), not for
  the SQL or pandas call it happens to contain.
- Every function returns a DataFrame with predictable columns and dtypes;
  timestamp columns are parsed to tz-aware UTC datetimes (the stored strings
  are ISO-8601 UTC; a handful lack the fractional part).
- Equal-count groups sort by name as a tiebreaker, so report ordering is stable
  across runs.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from . import paths

#: Columns every row-level read returns, in a stable order.
ROW_COLUMNS = [
    "id", "reference_system_time", "model_name", "provider_family", "time_guess",
    "inference_failure", "captured_image_filename", "parsed_time",
    "guessed_offset_minutes", "is_accurate", "webcam_model", "clock_model",
    "source_db",
]

#: Timestamp columns parsed to tz-aware UTC on every row-level read.
TIMESTAMP_COLUMNS = ("reference_system_time", "parsed_time")


# --------------------------------------------------------------------------
# Connections
# --------------------------------------------------------------------------

def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open the canonical DB read-only and expose it as ``inferences``.

    ``db_path`` defaults to :data:`stream_analysis.paths.CANONICAL_DB` — the
    output location :func:`stream_analysis.db_writer.export_canonical_db` writes
    — and callers may pass an alternate copy. Raises ``FileNotFoundError`` when
    the DB does not exist: experiments read *the artifact*, never a re-derived
    union of the sources (re-deriving would silently mask a missing or stale
    export, and materializing the union per connection is both wasteful and not
    the dataset under analysis).

    The connection is read-only (``mode=ro`` URI) and exposes the canonical
    table through a metadata-only temp view adding ``source_db = 'canonical'``.
    """
    path = Path(db_path) if db_path is not None else paths.CANONICAL_DB
    if not path.exists():
        raise FileNotFoundError(
            f"canonical DB not found at {path} — run the one-off export first: "
            f"cd analysis && uv run python -m experiments.reintegration.run --write"
        )
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.execute(
        f"CREATE TEMP VIEW inferences AS "
        f"SELECT *, 'canonical' AS source_db FROM {paths.CANONICAL_TABLE}"
    )
    return con


def _source_rows() -> sqlite3.Connection:
    """Open a connection that sees both source DBs as one database.

    Uses SQLite's ATTACH so the union is expressed in SQL, not Python loops,
    without materializing anything until read time. The connection is put in
    ``query_only`` mode: reads proceed, writes to the attached sources are
    refused (plain ATTACH + query_only rather than ``mode=ro`` URI attaches,
    which not every SQLite build honours).

    Private: :func:`db_writer` uses it to build the artifact, and
    :func:`source_rows` is the sanctioned way for an experiment to read the
    sources.
    """
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("ATTACH DATABASE ? AS prod", (str(paths.PROD_DB),))
    con.execute("ATTACH DATABASE ? AS dev", (str(paths.DEV_DB),))
    con.execute("PRAGMA query_only=ON")
    return con


# --------------------------------------------------------------------------
# Row reads
# --------------------------------------------------------------------------

def _frame(con: sqlite3.Connection, sql: str) -> pd.DataFrame:
    """Run ``sql`` and parse its timestamp columns to tz-aware UTC."""
    df = pd.read_sql(sql, con)
    for col in TIMESTAMP_COLUMNS:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], utc=True, format="ISO8601")
    return df


def rows(con: sqlite3.Connection) -> pd.DataFrame:
    """The full canonical dataset as one DataFrame, one row per inference.

    The starting point for every slice below and for anything in
    :mod:`stream_analysis.metrics`.
    """
    cols = ", ".join(ROW_COLUMNS)
    return _frame(con, f"SELECT {cols} FROM inferences")


def canonical_row_count() -> int:
    """How many rows the canonical dataset holds across both sources.

    Counts through the same SQL the export runs (:data:`stream_analysis.db_writer
    ._SELECT_CANONICAL`), so this is the number the artifact will contain rather
    than a second opinion computed in pandas. The re-integration report uses it
    to state what the export would keep; :func:`in_canonical_scope` is the pandas
    statement of the same rules, and ``test_slices`` asserts the two agree.
    """
    from . import db_writer  # local import: db_writer imports this module

    con = _source_rows()
    try:
        return con.execute(f"SELECT COUNT(*) FROM ({db_writer._SELECT_CANONICAL})",
                           paths.MAIN_PROVIDERS).fetchone()[0]
    finally:
        con.close()


def source_rows(source: str, *, parse_timestamps: bool = True) -> pd.DataFrame:
    """One *source* DB (``"prod"`` or ``"dev"``) as a DataFrame, unfiltered.

    The re-integration workstream characterizes the sources before the canonical
    export exists, so it needs the raw rows too. No filtering is applied: this
    is the pre-filter view — use :func:`canonical` for the scope rules.

    Pass ``parse_timestamps=False`` to keep ``reference_system_time`` as the raw
    stored string, for checks that inspect the text itself (whether it carries a
    fractional-seconds part) rather than the instant it denotes.

    Raises ``ValueError`` for any source other than the two known ones.
    """
    if source not in ("prod", "dev"):
        raise ValueError(f"unknown source {source!r}; expected 'prod' or 'dev'")
    con = _source_rows()
    try:
        df = pd.read_sql(f"SELECT * FROM {source}.inference_results", con)
    finally:
        con.close()
    if parse_timestamps:
        for col in TIMESTAMP_COLUMNS:
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], utc=True, format="ISO8601")
    return df


# --------------------------------------------------------------------------
# Canonical scope (the filter rules the one-off export applies)
# --------------------------------------------------------------------------

def in_canonical_scope(df: pd.DataFrame) -> pd.Series:
    """Boolean mask of rows the canonical dataset keeps.

    Mirrors the two rules :func:`stream_analysis.db_writer.export_canonical_db`
    applies when it writes the artifact: the provider must be one of the four
    main providers, and the row must reference a captured frame. Expressed here
    in pandas so the re-integration report can characterize the *sources* with
    the same rules the export uses, without re-implementing them in SQL.
    """
    return (df["provider_family"].isin(paths.MAIN_PROVIDERS)
            & df["captured_image_filename"].notna())


def canonical(df: pd.DataFrame) -> pd.DataFrame:
    """The rows of ``df`` that the canonical filter would keep."""
    return df[in_canonical_scope(df)]


def drop_reasons(df: pd.DataFrame) -> pd.Series:
    """Per-row explanation of why the canonical filter excludes it.

    Empty for kept rows; a semicolon-joined list of rules for dropped ones.
    Vectorized over ``df`` and returned as a Series aligned to its index, so it
    composes with any slice of the same frame.
    """
    in_scope = df["provider_family"].isin(paths.MAIN_PROVIDERS)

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
# Basic slices: counts and summaries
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
# Basic slices: integrity checks
# --------------------------------------------------------------------------

def duplicate_keys(df: pd.DataFrame) -> pd.DataFrame:
    """Rows whose (reference_system_time, provider_family) key appears more than once.

    Returns the offending rows (not just the keys), so a caller can inspect them.
    Empty when the key is unique, as it is by design in the canonical dataset.
    """
    dup = df.duplicated(["reference_system_time", "provider_family"], keep=False)
    return df[dup].sort_values(
        ["reference_system_time", "provider_family"]).reset_index(drop=True)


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


# --------------------------------------------------------------------------
# Coverage / cadence (data-quality workstream)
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


def collapse_gaps(gaps: pd.DataFrame) -> pd.DataFrame:
    """Collapse per-provider rows of the same outage into one row per gap.

    Input: :func:`gaps` output (one row per provider per gap). Output: one row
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
# Image references and the degenerate-frame screen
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


#: Thresholds for the degenerate-frame screen: a capture is degenerate when its
#: luminance stats say it carries no readable clock. Loose on purpose — this is
#: a regression guard, not a cleanup step (the full-archive scan found zero).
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
