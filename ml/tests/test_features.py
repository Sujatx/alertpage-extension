"""Leakage and meaning tests for leadml.features."""

import random

from leadml.features import FEATURES, Lead, View, build_features, parse_lead

MIN = 60_000


def lead(source='tg1', county='c|s', category='General Fire'):
    return Lead('radio', source, category, '', 'text', county, None)


def test_radio_and_both_cad_layouts_parse():
    radio = parse_lead(
        {
            'blob_text': '\n  (Sys - TG 1)\n\nAlert Category - General Fire\n\nAlert Keywords - fire\n\nTranscript - hello',
            'county': 'Erie',
            'state': 'New York',
        },
        '1 2026-Dec-01 14:16',
    )
    assert (radio.kind, radio.source, radio.category, radio.transcript, radio.county) == (
        'radio',
        'sys - tg 1',
        'General Fire',
        'hello',
        'erie|new york',
    )
    assert radio.radio_at == 1_796_152_560_000  # 14:16 US Eastern = 19:16 UTC
    cad1 = parse_lead({'blob_text': 'F1; ABINGTON; STA200; ELECTRICAL FIRE https://webapp07.montcopa.org/eoc/x'}, None)
    cad2 = parse_lead({'blob_text': '13:03: Electrical Fire; 2333 WELSH RD, HATFIELD, PA'}, None)
    assert (cad1.kind, cad1.source, cad1.category) == ('cad', 'cad:webapp07.montcopa.org', 'CAD')
    assert (cad2.source, cad2.radio_at) == ('cad:unknown', None)


def test_counts_recency_own_vs_all_and_same_lead_excluded():
    leads = {'a': lead(), 'b': lead(), 'c': lead(source='tg2'), 'x': lead()}
    views = [
        View(1, 'd1', 0 * MIN, 'a'),  # same dispatcher, 100 min before: outside 60 min, counts for recency
        View(2, 'd2', 70 * MIN, 'b'),  # other dispatcher, 30 min before: only visible to 'all'
        View(3, 'd1', 90 * MIN, 'c'),  # different source and same county/category
        View(9, 'd2', 95 * MIN, 'x'),  # the example's own lead opened earlier by the other dispatcher: never context
        View(9, 'd1', 100 * MIN, 'x'),
    ]
    example = {'lead_id': 9, 'dispatcher_id': 'd1', 'predicted_at': 100 * MIN, 'snapshot_sha256': 'x'}
    own = build_features([example], views, leads, 'own')[0]
    shared = build_features([example], views, leads, 'all')[0]
    assert set(own) == set(FEATURES)
    assert (own['source_leads_60m'], own['source_min_since_last']) == (0, 100)
    assert (shared['source_leads_60m'], shared['source_min_since_last']) == (1, 30)
    assert (own['county_cat_leads_60m'], own['county_cat_min_since_last']) == (1, 10)
    assert shared['county_cat_leads_60m'] == 2


def test_nothing_recent_hits_the_cap():
    f = build_features(
        [{'lead_id': 1, 'dispatcher_id': 'd', 'predicted_at': 0, 'snapshot_sha256': 'a'}], [View(1, 'd', 0, 'a')], {'a': lead()}, 'all'
    )[0]
    assert f['source_min_since_last'] == 24 * 60 and f['source_leads_60m'] == 0


def test_future_history_never_changes_features():
    """Leakage test: features from full history equal features from history cut at predicted_at."""
    rng = random.Random(0)
    leads = {
        f's{i}': lead(source=f'tg{i % 3}', county=f'c{i % 2}|s', category=rng.choice(['General Fire', 'Smoke Water Damage']))
        for i in range(40)
    }
    views = sorted((View(i, rng.choice(['d1', 'd2']), rng.randrange(0, 600 * MIN), f's{i}') for i in range(40)), key=lambda v: v.viewed_at)
    examples = [
        {'lead_id': v.lead_id, 'dispatcher_id': v.dispatcher_id, 'predicted_at': v.viewed_at, 'snapshot_sha256': v.snapshot_sha256}
        for v in views
    ]
    for visibility in ('own', 'all'):
        full = build_features(examples, views, leads, visibility)
        for x, f in zip(examples, full, strict=True):
            past = [v for v in views if v.viewed_at < x['predicted_at']]
            assert build_features([x], past, leads, visibility)[0] == f
