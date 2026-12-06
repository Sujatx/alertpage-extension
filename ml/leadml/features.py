"""Point-in-time features: what was knowable when the lead was opened (`predicted_at`).

Two kinds:
- Lead features come from the lead's own page (its text and header), shown at opening.
- Context features come from *other* leads opened strictly before `predicted_at`.
  `visibility='own'` counts only leads the same dispatcher opened (what the dispatcher's extension could know);
  `visibility='all'` counts leads opened by either dispatcher, by event time (the ideal shared view);
  `visibility='received'` adds the other dispatcher's openings only once the server had received them,
  CLOCK_MARGIN_MS before `predicted_at` (what a server-assisted extension could know; uploads run late).

The builder never receives decisions, notes, chat or anything after `predicted_at`, so it cannot
use them; tests/test_features.py checks that truncating history at `predicted_at` changes nothing.
Feature meanings: FEATURES (v1) and NOVELTY_FEATURES (v2) below (also docs/architecture/ml-pipeline.md section 2).
"""

import bisect
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Literal, NamedTuple

from leadml.config import CLOCK_MARGIN_MS, CONTEXT_WINDOW_MS, MS_PER_HOUR, MS_PER_MINUTE, RECENCY_CAP_MS

Visibility = Literal['own', 'all', 'received']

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

# v2 (experiment 006): incident novelty. Windows fixed in advance from experiment 002, not tuned.
NOVELTY_WINDOW_MS = 6 * MS_PER_HOUR  # address numbers and near-duplicates: same incident within 6 h
NOVELTY_GROUPS = {
    'address': ('has_address_number', 'county_addr_leads_6h'),
    'county_activity': ('county_leads_60m', 'county_min_since_last'),
    'exact_repeat': ('exact_repeat_24h',),
    'near_duplicate': ('county_max_text_sim_6h',),
}
NOVELTY_FEATURES = {
    'has_address_number': 'the lead text contains a 3-5 digit number (address-number proxy)',
    'county_addr_leads_6h': 'other leads from the same county in the previous 6 h sharing a 3-5 digit number with this lead',
    'county_leads_60m': 'other leads from the same county (any category) in the previous 60 min',
    'county_min_since_last': 'minutes since the last other lead from the same county, any category (capped at 24 h)',
    'exact_repeat_24h': 'other leads from the same county in the previous 24 h with identical text (case and spacing ignored)',
    'county_max_text_sim_6h': 'highest word-set Jaccard similarity to another lead from the same county in the previous 6 h (0 if none)',
}
ADDRESS_NUMBER = re.compile(r'\b\d{3,5}\b')  # crude: unit numbers and times also match (experiment 002)
WORD = re.compile(r'[a-z0-9]{2,}')
UNKNOWN_COUNTY = '|'  # county and state both missing: never matched with other leads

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
    """A dispatcher's first opening of a lead. received_at: when the server got it (None in tests: never received)."""

    lead_id: int
    dispatcher_id: str
    viewed_at: int
    snapshot_sha256: str
    received_at: int | None = None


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
            """SELECT lead_id, dispatcher_id, occurred_at, json_extract(payload, '$.snapshot_sha256'), received_at FROM (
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


def normalized_text(lead: Lead) -> str:
    return ' '.join(lead.transcript.lower().split())


def address_numbers(lead: Lead) -> frozenset[str]:
    return frozenset(ADDRESS_NUMBER.findall(lead.transcript))


def words(lead: Lead) -> frozenset[str]:
    return frozenset(WORD.findall(lead.transcript.lower()))


def jaccard(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


class _Index:
    """Per-key openings of leads sorted by time, for look-back queries under one visibility."""

    def __init__(self, views: Iterable[View], leads: dict[str, Lead], visibility: Visibility):
        self.visibility = visibility
        self.items: dict[tuple, list[View]] = defaultdict(list)
        self.times: dict[tuple, list[int]] = defaultdict(list)  # viewed_at of items[key], for bisect
        for v in sorted(views, key=lambda v: v.viewed_at):
            for key in self.keys(leads[v.snapshot_sha256], v.dispatcher_id):
                self.items[key].append(v)
                self.times[key].append(v.viewed_at)

    def keys(self, lead: Lead, dispatcher_id: str) -> list[tuple]:
        who = dispatcher_id if self.visibility == 'own' else '*'
        keys = [('source', who, lead.source), ('county_cat', who, lead.county, lead.category)]
        if lead.county != UNKNOWN_COUNTY:
            keys += [('county', who, lead.county), ('text', who, lead.county, normalized_text(lead))]
        return keys

    def before(self, key: tuple, t: int, lead_id: int, viewer: str, since: int | None = None) -> list[View]:
        """Other leads under `key` opened strictly before t (and at or after `since`) and visible to `viewer`, oldest first."""
        items, times = self.items.get(key, []), self.times.get(key, [])
        lo = 0 if since is None else bisect.bisect_left(times, since)
        return [
            v
            for v in items[lo : bisect.bisect_left(times, t)]
            if v.lead_id != lead_id
            and (
                self.visibility != 'received'
                or v.dispatcher_id == viewer
                or (v.received_at is not None and v.received_at <= t - CLOCK_MARGIN_MS)
            )
        ]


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
        source_key, county_key = index.keys(lead, x['dispatcher_id'])[:2]
        for name, key in (('source', source_key), ('county_cat', county_key)):
            prior = [v.viewed_at for v in index.before(key, t, x['lead_id'], x['dispatcher_id'])]
            row[f'{name}_leads_60m'] = float(sum(at > t - CONTEXT_WINDOW_MS for at in prior))
            row[f'{name}_min_since_last'] = min(t - prior[-1], RECENCY_CAP_MS) / MS_PER_MINUTE if prior else RECENCY_CAP_MS / MS_PER_MINUTE
        out.append(row)
    return out


def build_novelty_features(
    examples: Iterable[sqlite3.Row | dict], views: list[View], leads: dict[str, Lead], visibility: Visibility
) -> list[dict[str, float]]:
    """One dict per example (keys = NOVELTY_FEATURES), from other leads opened strictly before predicted_at.

    A lead with an unknown county gets no county matches (0, or the 24 h cap for recency).
    """
    index = _Index(views, leads, visibility)
    numbers = {sha: address_numbers(lead) for sha, lead in leads.items()}
    vocab = {sha: words(lead) for sha, lead in leads.items()}
    out = []
    for x in examples:
        sha, t, lid, who = x['snapshot_sha256'], x['predicted_at'], x['lead_id'], x['dispatcher_id']
        lead = leads[sha]
        row = dict.fromkeys(NOVELTY_FEATURES, 0.0)
        row['has_address_number'] = float(bool(numbers[sha]))
        row['county_min_since_last'] = RECENCY_CAP_MS / MS_PER_MINUTE
        if lead.county != UNKNOWN_COUNTY:
            county_key, text_key = index.keys(lead, who)[2:]
            day = index.before(county_key, t, lid, who, since=t - RECENCY_CAP_MS)
            recent = [v for v in day if v.viewed_at >= t - NOVELTY_WINDOW_MS]
            row['county_leads_60m'] = float(sum(v.viewed_at > t - CONTEXT_WINDOW_MS for v in day))
            if day:
                row['county_min_since_last'] = (t - day[-1].viewed_at) / MS_PER_MINUTE
            row['county_addr_leads_6h'] = float(sum(bool(numbers[sha] & numbers[v.snapshot_sha256]) for v in recent))
            row['county_max_text_sim_6h'] = max((jaccard(vocab[sha], vocab[v.snapshot_sha256]) for v in recent), default=0.0)
            row['exact_repeat_24h'] = float(len(index.before(text_key, t, lid, who, since=t - RECENCY_CAP_MS)))
        out.append(row)
    return out
