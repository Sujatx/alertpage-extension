"""Framing: the examples table, one row per confirmed decision (ml-pipeline.md section 1).

Columns: decision_event_id, lead_id, dispatcher_id, view_event_id, snapshot_sha256, predicted_at,
predicted_received_at, submitted_at, action, label. Times are epoch ms (UTC). predicted_at is the
dispatcher's first `lead_viewed` of the lead; label is 1 for Send Supervisor, 0 for noise. Only development
examples are built: predicted_at before TEST_START (the held-out test window and everything after it stay out).
"""

import hashlib
import sqlite3

from leadml.config import SQL_PARAMS

EXAMPLES_SQL = """
CREATE TABLE examples AS
WITH first_view AS (
  SELECT lead_id, dispatcher_id, event_id AS view_event_id, occurred_at, received_at,
         json_extract(payload, '$.snapshot_sha256') AS snapshot_sha256,  -- snapshots are keyed by content, not lead
         row_number() OVER (PARTITION BY lead_id, dispatcher_id ORDER BY occurred_at, event_seq) AS view_rank
    FROM raw.events WHERE event_type = 'lead_viewed' AND lead_id IS NOT NULL)
SELECT d.event_id AS decision_event_id, d.lead_id, d.dispatcher_id, v.view_event_id, v.snapshot_sha256,
       v.occurred_at AS predicted_at, v.received_at AS predicted_received_at,
       d.submitted_at, d.action, (d.action = :positive_action) AS label
  FROM raw.dispositions d
  JOIN first_view v ON v.lead_id = d.lead_id AND v.dispatcher_id = d.dispatcher_id AND v.view_rank = 1
 WHERE d.outcome_status = :label_status
   AND lower(trim(coalesce(d.internal_notes, ''))) <> :test_note
   AND v.occurred_at < :test_start_ms  -- held-out test window: never in development data (ADR-0019)
 ORDER BY v.occurred_at, d.event_id
"""


def build_examples(con: sqlite3.Connection) -> None:
    """Create `examples` in the derived DB from the attached raw snapshot."""
    con.execute(EXAMPLES_SQL, SQL_PARAMS)
    con.commit()


def examples_digest(con: sqlite3.Connection) -> str:
    """Hash of every example row in order: two builds from one snapshot must match."""
    h = hashlib.sha256()
    for row in con.execute('SELECT * FROM examples ORDER BY rowid'):
        h.update(repr(row).encode())
    return h.hexdigest()[:16]


def load_examples(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """Examples in time order, with the lead's own text and handling time.

    Adds `transcript` (the lead text shown when it was opened, available at predicted_at) and
    `handling_ms` (open to decision; an outcome for measuring workload, never a model input).
    Text stays in memory: never write it to run records.
    """
    con.row_factory = sqlite3.Row
    try:
        return con.execute(
            """SELECT x.*, json_extract(s.body, '$.blob_text') AS transcript, x.submitted_at - x.predicted_at AS handling_ms
                 FROM examples x JOIN raw.lead_snapshots s ON s.snapshot_sha256 = x.snapshot_sha256
                ORDER BY x.predicted_at, x.decision_event_id"""
        ).fetchall()
    finally:
        con.row_factory = None
