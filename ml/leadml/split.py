"""Chronological split: training only sees leads opened before validation starts."""

import sqlite3
from datetime import UTC, date, datetime

from leadml.config import MS_PER_SECOND, VALIDATION_START


def chronological_split(rows: list[sqlite3.Row], validation_start: str = VALIDATION_START) -> tuple[list, list]:
    """(train, validation) by `predicted_at` against a UTC date; never shuffled."""
    cutoff = datetime.combine(date.fromisoformat(validation_start), datetime.min.time(), UTC).timestamp() * MS_PER_SECOND
    return [r for r in rows if r['predicted_at'] < cutoff], [r for r in rows if r['predicted_at'] >= cutoff]


def _cutoff_ms(day: str) -> float:
    return datetime.combine(date.fromisoformat(day), datetime.min.time(), UTC).timestamp() * MS_PER_SECOND


def labelled_before(rows: list[sqlite3.Row], day: str) -> list[sqlite3.Row]:
    """Rows whose disposition was already submitted before a UTC date: the labels a live model could have trained on then."""
    cutoff = _cutoff_ms(day)
    return [r for r in rows if r['submitted_at'] is not None and r['submitted_at'] < cutoff]


def rolling_origin_folds(rows: list[sqlite3.Row], boundaries: list[str]) -> list[tuple[list, list]]:
    """Expanding-window folds from ascending UTC dates: fold i scores leads opened in [b_i, b_i+1) and trains on every
    lead opened AND dispositioned before b_i. Never shuffled; training rows always precede scored rows."""
    if sorted(set(boundaries)) != list(boundaries) or len(boundaries) < 2:
        raise ValueError('boundaries must be at least two ascending, distinct dates')
    folds = []
    for start, end in zip(boundaries, boundaries[1:], strict=False):
        before, after = chronological_split(rows, start)
        train, scored = labelled_before(before, start), chronological_split(after, end)[0]
        folds.append((train, scored))
    return folds
