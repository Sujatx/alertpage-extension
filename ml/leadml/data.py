"""Data access: locate snapshots and open the derived database with the raw snapshot attached read-only."""

import sqlite3
from pathlib import Path

from leadml.config import DERIVED_SUFFIX, SNAPSHOT_DIR


def latest_snapshot(directory: Path = SNAPSHOT_DIR) -> Path:
    """Newest raw snapshot (`apc_core-YYYY-MM-DD.sqlite`); derived files are skipped."""
    return max(p for p in directory.glob('*.sqlite') if not p.name.endswith(DERIVED_SUFFIX))


def derived_path(snapshot: Path) -> Path:
    """Derived tables for `snapshot` live next to it, never inside it."""
    return snapshot.with_name(snapshot.stem + DERIVED_SUFFIX)


def open_derived(snapshot: Path, *, fresh: bool = False) -> sqlite3.Connection:
    """Connection to the derived DB, with the snapshot attached read-only as schema `raw`.

    fresh=True deletes the derived file first, so every build starts from the raw data alone.
    """
    out = derived_path(snapshot)
    if fresh:
        out.unlink(missing_ok=True)
    con = sqlite3.connect(f'file:{out.as_posix()}', uri=True)
    con.execute('ATTACH DATABASE ? AS raw', (f'file:{snapshot.as_posix()}?mode=ro',))
    return con
