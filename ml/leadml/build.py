"""Rebuild the derived dataset from a snapshot and validate it. Used by the CLI and by experiments."""

import sqlite3
from pathlib import Path
from typing import NamedTuple

from leadml.checks import CheckResult, run_checks
from leadml.data import open_derived
from leadml.dataset import build_examples, examples_digest


class Build(NamedTuple):
    con: sqlite3.Connection  # derived DB with `raw` attached; the caller closes it
    digest: str
    results: list[CheckResult]


def build(snapshot: Path) -> Build:
    """Fresh examples table from `snapshot`, with its checks. Callers must reject it if `failed_checks` is not empty."""
    con = open_derived(snapshot, fresh=True)
    build_examples(con)
    return Build(con, examples_digest(con), run_checks(con))
