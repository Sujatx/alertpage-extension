"""Experiment 002: why does the text-only model (001) rank some Send Supervisor leads low?

Same model and parameters as 001, no changes. Two independent slices so a pattern must repeat:
  A: train 18-24 Nov, score 25-30 Nov (inside the training period, never validation)
  B: train 18-30 Nov, score 1-5 Dec (validation, as in 001; looked at, not tuned on)
Within each slice the scored Send Supervisor leads are split into thirds by score (low / high) and
compared with noise on lead fields and point-in-time context (only leads and claims before predicted_at).
Prints and records aggregates only; no lead text leaves memory.

    uv run python experiments/002_error_analysis.py
"""

import bisect
import json
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import MS_PER_HOUR, RANDOM_SEED, SLICE_A_START, VALIDATION_START
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.split import chronological_split
from leadml.tracking import write_run

RADIO = re.compile(
    r'^\((?P<source>.*)\) Alert Category - (?P<category>.*?) Alert Keywords - (?P<keywords>.*?) Transcript - (?P<transcript>.*)$', re.S
)
HEADER_TIME = re.compile(r'(\d{4}-[A-Z][a-z]{2}-\d{2} \d{2}:\d{2})$')
HEADER_UTC_OFFSET = timedelta(
    hours=-5
)  # shortcut: header is US Eastern (Q-17); EST holds for 18 Nov-5 Dec only, use zoneinfo for longer spans
NUMBER = re.compile(r'\b\d{3,5}\b')  # crude address-number proxy; unit and radio IDs also match
WINDOW_MS = MS_PER_HOUR
ADDRESS_WINDOW_MS = 6 * MS_PER_HOUR
SLICE_A = (SLICE_A_START, VALIDATION_START)  # (score from, score until); train on everything before `from`
PARAMS = {
    'model': 'as 001: tfidf 1-2 grams min_df 2 sublinear + logistic regression C 1 balanced',
    'slices': {'A': SLICE_A, 'B': 'validation'},
}


def parse_lead(blob: str) -> dict:
    """Split a lead's text into fields. Radio leads have source/category/keywords; CAD feed leads do not."""
    text = ' '.join(blob.split())
    m = RADIO.match(text)
    if not m:
        return {
            'kind': 'cad',
            'source': text.split(';')[1].strip().lower() if ';' in text else '',
            'category': 'CAD',
            'keywords': '',
            'transcript': text,
        }
    return {'kind': 'radio', **{k: m[k] for k in ('source', 'category', 'keywords', 'transcript')}}


def header_time_ms(header: str) -> int | None:
    m = HEADER_TIME.search(header or '')
    if not m:
        return None
    return int((datetime.strptime(m[1], '%Y-%b-%d %H:%M').replace(tzinfo=UTC) - HEADER_UTC_OFFSET).timestamp() * 1000)


def text_model():
    return make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True),
        LogisticRegression(C=1.0, class_weight='balanced', max_iter=2000, random_state=RANDOM_SEED),
    )


def main() -> None:
    snapshot = latest_snapshot()
    con, digest, results = build(snapshot)
    if failed := failed_checks(results):
        raise SystemExit(f'dataset rejected: {failed}')
    try:
        rows = load_examples(con)
        snaps = {
            sha: (json.loads(body), head)
            for sha, body, head in con.execute('SELECT snapshot_sha256, body, header_text FROM raw.lead_snapshots')
        }
        views = con.execute(
            """SELECT lead_id, min(occurred_at), json_extract(payload, '$.snapshot_sha256') FROM raw.events
                WHERE event_type = 'lead_viewed' AND lead_id IS NOT NULL GROUP BY lead_id"""
        ).fetchall()
        claims = con.execute('SELECT county_norm, claimed_at FROM raw.monitoring_claims WHERE county_norm IS NOT NULL').fetchall()
    finally:
        con.close()

    # Context index: every lead's first view by either dispatcher, keyed for look-back before predicted_at.
    index = defaultdict(list)  # key -> sorted [(time, lead_id, numbers)]
    for lead_id, t, sha in sorted(views, key=lambda v: v[1]):
        body, _ = snaps[sha]
        f = parse_lead(body['blob_text'])
        county = (body.get('county', '').lower(), body.get('state', '').lower())
        nums = frozenset(NUMBER.findall(f['transcript']))
        for key in (('county', county), ('source', f['source']), ('county_cat', county, f['category'])):
            index[key].append((t, lead_id, nums))
    claim_index = defaultdict(list)
    for county, t in sorted(claims, key=lambda c: c[1]):
        claim_index[county].append(t)

    def recent(key, t, lead_id, window):
        items = index.get(key, [])
        lo = bisect.bisect_left(items, (t - window,))
        hi = bisect.bisect_left(items, (t,))
        return [it for it in items[lo:hi] if it[1] != lead_id]

    def describe(r) -> dict:
        body, head = snaps[r['snapshot_sha256']]
        f = parse_lead(r['transcript'])
        county = (body.get('county', '').lower(), body.get('state', '').lower())
        t, lid = r['predicted_at'], r['lead_id']
        nums = set(NUMBER.findall(f['transcript']))
        ht = header_time_ms(head)
        ct = claim_index.get(county[0], [])
        return {
            'water_damage_category': 'Smoke Water Damage' in f['category'],
            'general_fire_only': f['category'] == 'General Fire',
            'cad_feed': f['kind'] == 'cad',
            'two_tone_marker': '[Two Tone' in f['transcript'],
            'transcript_words_over_60': len(f['transcript'].split()) > 60,
            'opened_within_5_min_of_radio_time': ht is not None and t - ht <= 5 * 60_000,
            'same_county_lead_last_hour': bool(recent(('county', county), t, lid, WINDOW_MS)),
            'same_source_lead_last_hour': bool(recent(('source', f['source']), t, lid, WINDOW_MS)),
            'same_county_and_category_last_hour': bool(recent(('county_cat', county, f['category']), t, lid, WINDOW_MS)),
            'shares_number_with_same_county_lead_last_6h': any(
                nums & it[2] for it in recent(('county', county), t, lid, ADDRESS_WINDOW_MS)
            ),
            'county_claim_last_hour': bisect.bisect_left(ct, t) > bisect.bisect_left(ct, t - WINDOW_MS),
        }

    train_all, valid = chronological_split(rows)
    _, slice_a_score = chronological_split(train_all, SLICE_A[0])
    slice_a_train, _ = chronological_split(train_all, SLICE_A[0])
    slices = {'A': (slice_a_train, slice_a_score), 'B': (train_all, valid)}

    metrics = {}
    for name, (train, scored) in slices.items():
        model = text_model().fit([r['transcript'] for r in train], [r['label'] for r in train])
        scores = model.predict_proba([r['transcript'] for r in scored])[:, 1]
        pos = sorted((s, i) for i, s in enumerate(scores) if scored[i]['label'])
        third = len(pos) // 3
        groups = {
            'ss_low': [scored[i] for _, i in pos[:third]],
            'ss_high': [scored[i] for _, i in pos[-third:]],
            'noise': [r for r in scored if not r['label']],
        }
        described = {g: [describe(r) for r in rs] for g, rs in groups.items()}
        features = list(next(iter(described['noise'])).keys())
        metrics[name] = {
            'n_scored': len(scored),
            'n_ss': len(pos),
            'group_sizes': {g: len(v) for g, v in described.items()},
            'feature_rates': {f: {g: round(sum(d[f] for d in v) / len(v), 3) for g, v in described.items()} for f in features},
        }

    path = write_run('002_error_analysis', snapshot, digest, PARAMS, metrics)
    print(f'run record: {path.name}')
    for name, m in metrics.items():
        print(f'\nslice {name}: scored {m["n_scored"]}, Send Supervisor {m["n_ss"]}, groups {m["group_sizes"]}')
        print(f'{"feature":48} {"SS low":>7} {"SS high":>8} {"noise":>7}')
        for f, rates in m['feature_rates'].items():
            print(f'{f:48} {rates["ss_low"]:7.0%} {rates["ss_high"]:8.0%} {rates["noise"]:7.0%}')


if __name__ == '__main__':
    main()
