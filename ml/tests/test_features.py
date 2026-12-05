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


# ---------- v2: novelty features (experiment 006) ----------

from leadml.config import CLOCK_MARGIN_MS  # noqa: E402
from leadml.features import NOVELTY_FEATURES, NOVELTY_GROUPS, address_numbers, build_novelty_features, jaccard, normalized_text, words  # noqa: E402

HOUR = 60 * MIN


def text_lead(text, county='c|s'):
    return Lead('radio', 'tg1', 'General Fire', '', text, county, None)


def example(lead_id=9, who='d1', t=10 * HOUR, sha='x'):
    return {'lead_id': lead_id, 'dispatcher_id': who, 'predicted_at': t, 'snapshot_sha256': sha}


def test_novelty_parsing():
    a = text_lead('Engine 12 to 1450  Main  St, unit 7  at 0930')
    assert address_numbers(a) == {'1450', '0930'}  # 3-5 digits only; times also match (known proxy limit)
    assert normalized_text(text_lead(' Fire  AT\nMain ')) == 'fire at main'
    assert words(text_lead('A fire, at 12 Main!')) == {'fire', 'at', '12', 'main'}
    assert jaccard(frozenset(), frozenset({'a'})) == 0.0 and jaccard(frozenset({'a', 'b'}), frozenset({'a'})) == 0.5
    assert set(NOVELTY_FEATURES) == {f for group in NOVELTY_GROUPS.values() for f in group}


def test_novelty_counts_windows_and_repeats():
    leads = {
        'x': text_lead('smoke at 1450 main street'),
        'same': text_lead('Smoke at  1450 MAIN street'),  # exact repeat after normalising
        'near': text_lead('smoke showing 1450 main'),
        'old': text_lead('smoke at 1450 main street'),  # 7 h before: outside 6 h, inside 24 h
        'other_county': text_lead('smoke at 1450 main street', county='z|s'),
    }
    t = 10 * HOUR
    views = [
        View(1, 'd1', t - 7 * HOUR, 'old'),
        View(2, 'd1', t - 6 * HOUR, 'same'),  # exactly 6 h before: inside the 6 h window
        View(3, 'd1', t - 30 * MIN, 'near'),
        View(4, 'd1', t - 10 * MIN, 'other_county'),
        View(5, 'd1', t, 'near'),  # same moment as the opening: not before, never counted
        View(9, 'd2', t - 5 * MIN, 'x'),  # the example's own lead opened earlier by the other dispatcher: never context
    ]
    f = build_novelty_features([example(t=t)], views, leads, 'all')[0]
    assert f['has_address_number'] == 1 and f['county_addr_leads_6h'] == 2  # 'same' and 'near'
    assert f['county_leads_60m'] == 1 and f['county_min_since_last'] == 30
    assert f['exact_repeat_24h'] == 2  # 'same' and 'old'
    assert f['county_max_text_sim_6h'] == 1.0


def test_missing_county_and_text_give_neutral_values():
    leads = {'x': text_lead('', county='|'), 'y': text_lead('', county='|')}
    f = build_novelty_features([example()], [View(1, 'd1', 9 * HOUR, 'y')], leads, 'all')[0]
    assert f == dict.fromkeys(NOVELTY_FEATURES, 0.0) | {'county_min_since_last': 24 * 60}
    g = build_novelty_features([example()], [View(1, 'd1', 9 * HOUR, 'y')], {'x': text_lead(''), 'y': text_lead('')}, 'all')[0]
    assert g['has_address_number'] == 0 and g['county_max_text_sim_6h'] == 0 and g['county_leads_60m'] == 0


def test_visibility_own_all_received():
    leads = {
        'x': text_lead('fire 1450 main'),
        'a': text_lead('fire 1450 main'),
        'b': text_lead('fire 1450 main'),
        'c': text_lead('fire 1450 main'),
    }
    t = 10 * HOUR
    views = [
        View(1, 'd1', t - 20 * MIN, 'a', received_at=t + HOUR),  # own: visible at once, even if uploaded late
        View(2, 'd2', t - 20 * MIN, 'b', received_at=t - CLOCK_MARGIN_MS),  # other, received in time
        View(3, 'd2', t - 20 * MIN, 'c', received_at=t - CLOCK_MARGIN_MS + 1),  # other, received too close to opening
    ]
    counts = {vis: build_novelty_features([example(t=t)], views, leads, vis)[0]['county_leads_60m'] for vis in ('own', 'all', 'received')}
    assert counts == {'own': 1, 'all': 3, 'received': 2}
    v1 = build_features([example(t=t)], views, leads, 'received')[0]
    assert v1['county_cat_leads_60m'] == 2


def test_future_history_never_changes_novelty_features():
    """Leakage test for v2 and the received view: what was not opened, or not yet received, by predicted_at changes nothing."""
    rng = random.Random(1)
    texts = ['fire at 1450 main', 'smoke 22 oak 1450', 'alarm 300 pine', 'fire at 1450 main']
    leads = {f's{i}': text_lead(rng.choice(texts), county=f'c{i % 2}|s') for i in range(40)}
    views = sorted(
        (View(i, rng.choice(['d1', 'd2']), (t := rng.randrange(0, 600 * MIN)), f's{i}', t + rng.randrange(0, 3 * HOUR)) for i in range(40)),
        key=lambda v: v.viewed_at,
    )
    for visibility in ('own', 'all', 'received'):
        for v in views:
            x = example(v.lead_id, v.dispatcher_id, v.viewed_at, v.snapshot_sha256)
            full = build_novelty_features([x], views, leads, visibility)[0]
            past = [
                p
                for p in views
                if p.viewed_at < v.viewed_at
                and (visibility != 'received' or p.dispatcher_id == v.dispatcher_id or p.received_at <= v.viewed_at - CLOCK_MARGIN_MS)
            ]
            assert build_novelty_features([x], past, leads, visibility)[0] == full
            assert build_features([x], past, leads, visibility)[0] == build_features([x], views, leads, visibility)[0]
