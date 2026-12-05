"""Shared constants. Change a rule here, never by copying it into an experiment."""

from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_DIR = REPO_ROOT / 'captures' / 'db'  # local only: snapshots hold transcripts and chat
DERIVED_SUFFIX = '.ml.sqlite'
RUNS_DIR = REPO_ROOT / 'ml' / 'runs'  # run records: identifiers, parameters, numbers only (in git)
PREDICTIONS_DIR = REPO_ROOT / 'captures' / 'runs'  # per-lead scores of each run: local only, never in git
REPORT_DIR = REPO_ROOT / 'ml' / 'report'  # generated HTML report: derived, not in git
REGISTRY_FILE = REPO_ROOT / 'ml' / 'registry.json'  # Argus candidates, releases and benchmarks (in git)

# Framing (ml-pipeline.md section 1, ADR-0017)
POSITIVE_ACTION = 'send_supervisor'  # label 1; every other action is noise (0)
LABEL_STATUS = 'confirmed'  # only confirmed dispositions become examples
TEST_NOTE = 'test'  # internal note of a dispatcher's test click, not a real decision

# Chronological split of the 2026-12-05 snapshot (ml-pipeline.md section 3): earlier days train, these validate.
VALIDATION_START = '2026-12-01'  # UTC date, inclusive
SLICE_A_START = '2026-11-25'  # slice A: train before this date, score until VALIDATION_START
RANDOM_SEED = 0

# Held-out test window (ADR-0019, registry benchmark test-2026-12-06-16): UTC dates, end exclusive.
# Development examples stop at TEST_START, so no normal workflow can load test-window or later leads.
TEST_START = '2026-12-06'
TEST_END = '2026-12-17'

MS_PER_SECOND = 1000
MS_PER_MINUTE = 60_000
MS_PER_HOUR = 3_600_000
MS_PER_DAY = 86_400_000
LATE_ARRIVAL_MS = MS_PER_HOUR  # soft check: events reaching the server later than this
TEST_START_MS = int(datetime.fromisoformat(TEST_START).replace(tzinfo=UTC).timestamp()) * MS_PER_SECOND

# Context features (leadml/features.py)
CONTEXT_WINDOW_MS = MS_PER_HOUR  # "recent" = opened in the previous hour
RECENCY_CAP_MS = 24 * MS_PER_HOUR  # "minutes since last" stops here; the cap means nothing recent
CLOCK_MARGIN_MS = 5 * MS_PER_SECOND  # 'received' context: server receipt must precede opening by this (client clocks ran up to 3.3 s ahead)

SQL_PARAMS = {  # named parameters available to every dataset and check query
    'positive_action': POSITIVE_ACTION,
    'label_status': LABEL_STATUS,
    'test_note': TEST_NOTE,
    'ms_per_second': MS_PER_SECOND,
    'ms_per_day': MS_PER_DAY,
    'late_arrival_ms': LATE_ARRIVAL_MS,
    'test_start_ms': TEST_START_MS,
}
