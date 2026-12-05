"""Point-in-time features: what was knowable when the lead was opened (`predicted_at`).

Two kinds:
- Lead features come from the lead's own page (its text and header), shown at opening.
- Context features come from *other* leads opened strictly before `predicted_at`.
  `visibility='own'` counts only leads the same dispatcher opened (what her extension could know);
  `visibility='all'` counts leads opened by either dispatcher, by event time (the ideal shared view).

The builder never receives decisions, notes, chat or anything after `predicted_at`, so it cannot
use them; tests/test_features.py checks that truncating history at `predicted_at` changes nothing.
Feature meanings: FEATURES below (also docs/architecture/ml-pipeline.md section 2).
"""

import bisect
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Literal, NamedTuple

from leadml.config import CONTEXT_WINDOW_MS, MS_PER_MINUTE, RECENCY_CAP_MS

Visibility = Literal['own', 'all']

FEATURES = {
    'is_water_damage': 'alert category includes Smoke Water Damage',
    'is_general_fire_only': 'alert category is exactly General Fire',
    'is_cad_feed': 'lead is a CAD incident feed, not a radio transcript',
    'radio_age_min': 'minutes from the radio/CAD time in the header to opening (negative clamped to 0)',
    'source_leads_60m': 'other leads from the same source (radio talkgroup or CAD feed) opened in the previous 60 min',
    'source_min_since_last': 'minutes since the last other lead from the same source (capped at 24 h = none recent)',
    'county_cat_leads_60m': 'other leads with the same county, state and alert category in the previous 60 min',
    'county_cat_min_since_last': 'minutes since the last other lead with the same county, state and category (capped at 24 h)',
}

RADIO = re.compile(
    r'^\((?P<source>.*)\) Alert Category - (?P<category>.*?) Alert Keywords - (?P<keywords>.*?) Transcript - (?P<transcript>.*)$', re.S
)
URL_HOST = re.compile(r'https?://([^/\s]+)')
HEADER_TIME = re.compile(r'(\d{4}-[A-Z][a-z]{2}-\d{2} \d{2}:\d{2})$')
HEADER_UTC_OFFSET = timedelta(hours=-5)  # shortcut: header is US Eastern (Q-17); EST is right until 2027-03-14, use zoneinfo before then


class Lead(NamedTuple):
    """One lead's page content as shown at opening, parsed."""

    kind: Literal['radio', 'cad']
    source: str
    category: str
    keywords: str
    transcript: str
    county: str  # 'county|state', lower case
    radio_at: int | None  # header time, epoch ms UTC


class View(NamedTuple):
    """A dispatcher's first opening of a lead."""

    lead_id: int
    dispatcher_id: str
    viewed_at: int
    snapshot_sha256: str


def parse_lead(body: dict, header: str | None) -> Lead:
    """Parse a snapshot body + header. Radio leads have source/category/keywords; CAD feeds get category 'CAD'."""
    text = ' '.join(body.get('blob_text', '').split())
    county = f'{body.get("county", "").strip().lower()}|{body.get("state", "").strip().lower()}'
    m = HEADER_TIME.search(header or '')
    radio_at = int((datetime.strptime(m[1], '%Y-%b-%d %H:%M').replace(tzinfo=UTC) - HEADER_UTC_OFFSET).timestamp() * 1000) if m else None
    if r := RADIO.match(text):
        return Lead('radio', r['source'].lower(), r['category'], r['keywords'], r['transcript'], county, radio_at)
    host = URL_HOST.search(text)
    return Lead('cad', f'cad:{host[1].lower() if host else "unknown"}', 'CAD', '', text, county, radio_at)


def load_context(con: sqlite3.Connection) -> tuple[list[View], dict[str, Lead]]:
    """Every (lead, dispatcher) first view and every parsed snapshot, from the attached raw snapshot."""
    views = [
        View(*row)
        for row in con.execute(
            """SELECT lead_id, dispatcher_id, occurred_at, json_extract(payload, '$.snapshot_sha256') FROM (
                 SELECT *, row_number() OVER (PARTITION BY lead_id, dispatcher_id ORDER BY occurred_at, event_seq) AS view_rank
                   FROM raw.events WHERE event_type = 'lead_viewed' AND lead_id IS NOT NULL)
                WHERE view_rank = 1 ORDER BY occurred_at"""
        )
    ]
    leads = {
        sha: parse_lead(json.loads(body), header)
        for sha, body, header in con.execute('SELECT snapshot_sha256, body, header_text FROM raw.lead_snapshots')
    }
    return views, leads


class _Index:
    """Per-key sorted opening times of leads, for look-back queries."""

    def __init__(self, views: Iterable[View], leads: dict[str, Lead], visibility: Visibility):
        self.visibility = visibility
        self.items: dict[tuple, list[tuple[int, int]]] = defaultdict(list)
        for v in sorted(views, key=lambda v: v.viewed_at):
            for key in self.keys(leads[v.snapshot_sha256], v.dispatcher_id):
                self.items[key].append((v.viewed_at, v.lead_id))

    def keys(self, lead: Lead, dispatcher_id: str) -> list[tuple]:
        who = dispatcher_id if self.visibility == 'own' else '*'
        return [('source', who, lead.source), ('county_cat', who, lead.county, lead.category)]

    def before(self, key: tuple, t: int, lead_id: int) -> list[int]:
        """Opening times of other leads under `key`, strictly before t, oldest first."""
        items = self.items.get(key, [])
        return [at for at, lid in items[: bisect.bisect_left(items, (t,))] if lid != lead_id]


def build_features(
    examples: Iterable[sqlite3.Row | dict], views: list[View], leads: dict[str, Lead], visibility: Visibility
) -> list[dict[str, float]]:
    """One feature dict per example (keys = FEATURES), using only views strictly before its predicted_at."""
    index = _Index(views, leads, visibility)
    out = []
    for x in examples:
        lead, t = leads[x['snapshot_sha256']], x['predicted_at']
        row = {
            'is_water_damage': float('Smoke Water Damage' in lead.category),
            'is_general_fire_only': float(lead.category == 'General Fire'),
            'is_cad_feed': float(lead.kind == 'cad'),
            'radio_age_min': max(0.0, (t - lead.radio_at) / MS_PER_MINUTE) if lead.radio_at is not None else 0.0,
        }
        source_key, county_key = index.keys(lead, x['dispatcher_id'])
        for name, key in (('source', source_key), ('county_cat', county_key)):
            prior = index.before(key, t, x['lead_id'])
            row[f'{name}_leads_60m'] = float(sum(at > t - CONTEXT_WINDOW_MS for at in prior))
            row[f'{name}_min_since_last'] = min(t - prior[-1], RECENCY_CAP_MS) / MS_PER_MINUTE if prior else RECENCY_CAP_MS / MS_PER_MINUTE
        out.append(row)
    return out
