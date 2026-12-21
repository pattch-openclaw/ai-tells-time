"""Shared library for the AI Tells Time retrospective analysis.

Modules:
    db       DuckDB connections + canonical loader for the re-integrated dataset
    metrics  shared metric definitions (circular signed error, accuracy, Wilson CI)
    plotting consistent chart styling; save-to-reports convention

Experiments import from this package only (PLAN.md §4.1).
"""

__all__ = ["db", "metrics", "plotting"]
