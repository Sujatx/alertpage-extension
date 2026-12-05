"""Chronological split: training only sees leads opened before validation starts."""

import sqlite3
from datetime import UTC, date, datetime

from leadml.config import MS_PER_SECOND, VALIDATION_START


def chronological_split(rows: list[sqlite3.Row], validation_start: str = VALIDATION_START) -> tuple[list, list]:
    """(train, validation) by `predicted_at` against a UTC date; never shuffled."""
    cutoff = datetime.combine(date.fromisoformat(validation_start), datetime.min.time(), UTC).timestamp() * MS_PER_SECOND
    return [r for r in rows if r['predicted_at'] < cutoff], [r for r in rows if r['predicted_at'] >= cutoff]
