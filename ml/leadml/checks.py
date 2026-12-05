"""Validation of the examples table and the raw snapshot behind it.

Levels: `fail` guards an invariant (must be 0, the build is rejected); `warn` should be 0 and needs a
look; `info` is context for the report.
"""

import sqlite3
from typing import Literal, NamedTuple

from leadml.config import SQL_PARAMS

Level = Literal['fail', 'warn', 'info']


class CheckResult(NamedTuple):
    name: str
    value: object
    level: Level


VIEWED = "SELECT DISTINCT lead_id, dispatcher_id FROM raw.events WHERE event_type = 'lead_viewed' AND lead_id IS NOT NULL"

CHECKS: list[tuple[str, str, Level]] = [
    ('examples', 'SELECT count(*) FROM examples', 'info'),
    ('Send Supervisor examples (label 1)', 'SELECT sum(label) FROM examples', 'info'),
    (
        'period (UTC, by predicted_at)',
        "SELECT date(min(predicted_at) / :ms_per_second, 'unixepoch') || ' to ' || date(max(predicted_at) / :ms_per_second, 'unixepoch') FROM examples",
        'info',
    ),
    (
        'days in the period with no examples',
        'SELECT (max(predicted_at) / :ms_per_day - min(predicted_at) / :ms_per_day + 1) - count(DISTINCT predicted_at / :ms_per_day) FROM examples',
        'warn',
    ),
    ('decision before its view', 'SELECT count(*) FROM examples WHERE submitted_at < predicted_at', 'fail'),
    ('duplicate decisions', 'SELECT count(*) - count(DISTINCT decision_event_id) FROM examples', 'fail'),
    ('duplicate event_id in raw events', 'SELECT count(*) - count(DISTINCT event_id) FROM raw.events', 'fail'),
    ('leads with more than one example', 'SELECT count(*) FROM (SELECT lead_id FROM examples GROUP BY 1 HAVING count(*) > 1)', 'warn'),
    (
        'confirmed decisions with no view by that dispatcher (dropped)',
        'SELECT count(*) FROM raw.dispositions d WHERE outcome_status = :label_status AND NOT EXISTS '
        "(SELECT 1 FROM raw.events e WHERE e.event_type = 'lead_viewed' AND e.lead_id = d.lead_id AND e.dispatcher_id = d.dispatcher_id)",
        'warn',
    ),
    ('decisions not confirmed (excluded)', 'SELECT count(*) FROM raw.dispositions WHERE outcome_status <> :label_status', 'info'),
    (
        'decisions noted "test" (excluded)',
        "SELECT count(*) FROM raw.dispositions WHERE lower(trim(coalesce(internal_notes, ''))) = :test_note",
        'info',
    ),
    (
        'opened but never decided by that dispatcher (context only)',
        f'SELECT count(*) FROM ({VIEWED}) v WHERE NOT EXISTS (SELECT 1 FROM raw.dispositions d WHERE d.lead_id = v.lead_id AND d.dispatcher_id = v.dispatcher_id)',
        'info',
    ),
    ('leads opened by both dispatchers', f'SELECT count(*) FROM (SELECT lead_id FROM ({VIEWED}) GROUP BY 1 HAVING count(*) > 1)', 'info'),
    (
        'examples with no snapshot content',
        'SELECT count(*) FROM examples x WHERE NOT EXISTS (SELECT 1 FROM raw.lead_snapshots s WHERE s.snapshot_sha256 = x.snapshot_sha256)',
        'fail',
    ),
    (
        'examples whose content repeats an earlier lead exactly',
        'SELECT count(*) FROM examples x JOIN raw.lead_snapshots s ON s.snapshot_sha256 = x.snapshot_sha256 WHERE s.lead_id <> x.lead_id',
        'info',
    ),
    (
        'snapshots with empty transcript',
        "SELECT count(*) FROM raw.lead_snapshots WHERE trim(coalesce(json_extract(body, '$.blob_text'), '')) = ''",
        'warn',
    ),
    (
        'snapshots with no county',
        "SELECT count(*) FROM raw.lead_snapshots WHERE trim(coalesce(json_extract(body, '$.county'), '')) = ''",
        'warn',
    ),
    ('events with client clock ahead of server', 'SELECT count(*) FROM raw.events WHERE occurred_at > received_at', 'warn'),
    ('largest client-ahead gap (s)', 'SELECT coalesce(max(occurred_at - received_at), 0) * 1.0 / :ms_per_second FROM raw.events', 'info'),
    (
        'lead views received late',
        "SELECT count(*) FROM raw.events WHERE event_type = 'lead_viewed' AND received_at - occurred_at > :late_arrival_ms",
        'info',
    ),
]


def run_checks(con: sqlite3.Connection) -> list[CheckResult]:
    """Run every check against the derived DB (with `raw` attached)."""
    return [CheckResult(name, con.execute(sql, SQL_PARAMS).fetchone()[0], level) for name, sql, level in CHECKS]


def failed_checks(results: list[CheckResult]) -> list[str]:
    return [r.name for r in results if r.level == 'fail' and r.value]


def format_report(results: list[CheckResult]) -> str:
    """Markdown table; hard failures marked FAIL, soft findings marked check."""
    mark = {'fail': 'FAIL', 'warn': 'check'}
    lines = ['| check | value | |', '|---|---|---|']
    lines += [f'| {r.name} | {r.value} | {mark[r.level] if r.level in mark and r.value else ""} |' for r in results]
    return '\n'.join(lines)
