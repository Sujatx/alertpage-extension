"""The framing rules in docs/architecture/ml-pipeline.md section 1, on a tiny raw DB built from the real D1 schema."""

import json
import sqlite3
from pathlib import Path

from leadml.checks import CheckResult, run_checks
from leadml.data import open_derived
from leadml.dataset import build_examples, examples_digest

SCHEMA = Path(__file__).resolve().parents[2] / 'server' / 'migrations' / '0001_init.sql'


def make_raw(path, views, decisions):
    con = sqlite3.connect(path)
    con.executescript(SCHEMA.read_text(encoding='utf-8'))
    for i, (disp, lead, t) in enumerate(views):
        con.execute(
            """INSERT INTO events (event_id, event_type, category, schema_version, source, dispatcher_id, batch_id, session_id,
               lead_id, occurred_at, received_at, tz_offset_min, tz_name, extension_version, collector_version, payload, payload_sha256)
               VALUES (?, 'lead_viewed', 'page_observation', 1, 'test', ?, 'b', 's', ?, ?, ?, 0, 'UTC', 'x', 'x', ?, 'h')""",
            (f'v{i}', disp, lead, t, t + 1000, json.dumps({'snapshot_sha256': 'same' if lead in (1, 7) else f'sha{lead}'})),
        )
    for i, (disp, lead, action, t, status, notes) in enumerate(decisions):
        con.execute(
            """INSERT INTO dispositions (event_id, lead_id, dispatcher_id, action, submitted_at, internal_notes, dup_marker,
               outcome_status, derive_rule_version) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 't')""",
            (f'd{i}', lead, disp, action, t, notes, status),
        )
    body = json.dumps({'blob_text': 'x', 'county': 'c'})
    for lead in {lead for _, lead, _ in views} - {7}:  # lead 7 repeats lead 1's content, so it has no row of its own
        con.execute(
            'INSERT INTO lead_snapshots VALUES (?, ?, 0, ?, ?, ?)', ('same' if lead == 1 else f'sha{lead}', lead, f'v{lead}', 'h', body)
        )
    con.commit()
    con.close()


def build(raw: Path) -> tuple[list[CheckResult], str, list[tuple]]:
    con = open_derived(raw, fresh=True)
    try:
        build_examples(con)
        rows = con.execute('SELECT lead_id, dispatcher_id, predicted_at, label FROM examples ORDER BY predicted_at').fetchall()
        return run_checks(con), examples_digest(con), rows
    finally:
        con.close()


def test_framing_rules(tmp_path):
    raw = tmp_path / 'raw.sqlite'
    make_raw(
        raw,
        views=[
            ('a', 1, 100),
            ('a', 1, 200),  # re-opened: t0 stays at the first view
            ('a', 2, 400),
            ('b', 2, 410),  # opened by both, b decided
            ('a', 3, 600),
            ('a', 4, 700),
            ('a', 5, 800),
            ('b', 7, 900),
        ],
        decisions=[
            ('a', 1, 'send_supervisor', 300, 'confirmed', 'AP318'),
            ('b', 2, 'mark_as_duplicate', 500, 'confirmed', 'dup'),
            ('a', 3, 'do_not_send', 650, 'unconfirmed', 'dup'),  # not confirmed: no example
            ('a', 4, 'do_not_send', 750, 'confirmed', ' Test'),  # test click: no example
            ('b', 7, 'mark_as_duplicate', 950, 'confirmed', 'dup'),
        ],
    )
    results, dig, rows = build(raw)
    assert rows == [(1, 'a', 100, 1), (2, 'b', 410, 0), (7, 'b', 900, 0)]
    checks = {name: value for name, value, _ in results}
    assert checks['opened but never decided by that dispatcher (context only)'] == 2  # lead 2 by a, lead 5
    assert checks['examples whose content repeats an earlier lead exactly'] == 1
    assert all(value == 0 for name, value, level in results if level == 'fail')
    assert build(raw)[1] == dig  # same snapshot -> identical dataset


def test_decision_before_view_is_rejected(tmp_path):
    raw = tmp_path / 'raw.sqlite'
    make_raw(raw, views=[('a', 1, 1000)], decisions=[('a', 1, 'send_supervisor', 900, 'confirmed', 'AP318')])
    results, _, _ = build(raw)
    assert dict((n, v) for n, v, _ in results)['decision before its view'] == 1


def test_test_window_never_enters_development_examples(tmp_path):
    from leadml.config import TEST_START_MS

    raw = tmp_path / 'raw.sqlite'
    t = TEST_START_MS
    make_raw(
        raw,
        views=[('a', 1, t - 1), ('a', 2, t), ('a', 3, t + 30 * 86_400_000)],  # last ms before, first ms of, after the window
        decisions=[('a', lead, 'send_supervisor', t + 60_000, 'confirmed', 'AP318') for lead in (1, 2)]
        + [('a', 3, 'do_not_send', t + 31 * 86_400_000, 'confirmed', 'dup')],
    )
    _, _, rows = build(raw)
    assert [r[0] for r in rows] == [1]  # decided inside the window, but opened before it: development
