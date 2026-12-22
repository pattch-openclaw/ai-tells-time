"""Shared library for the AI Tells Time stream analysis.

Modules, by what they answer:

    paths       where the data lives, and the constants defining its scope
    loader      open the dataset, read rows, slice them with pandas
    db_writer   build the canonical artifact (the only module that writes)
    metrics     shared metric definitions (circular signed error, accuracy, Wilson CI)
    plotting    consistent chart styling; save-to-reports convention
    reporting   markdown report builder (mdformat-normalized, deterministic)

Experiments import from this package only (PLAN.md §4.1). SQL appears in the
loader's row reads and ``db_writer``'s export, nowhere else; everything derived
is pandas (see AGENTS.md §"Reuse existing machinery").
"""

__all__ = ["paths", "loader", "db_writer", "metrics", "plotting", "reporting"]
