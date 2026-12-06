"""The exported model and its written scoring spec must reproduce scikit-learn (ADR-0021, step 1)."""

import json
import math

import pytest
from sklearn.feature_extraction.text import TfidfVectorizer

from leadml.export import FIXTURE, build_fixture, contributions, score_with_spec, tokens
from leadml.models import TEXT_PARAMS, fit_model

TOLERANCE = 1e-6


@pytest.fixture(scope='module')
def fixture():
    return build_fixture()


def test_spec_scores_equal_scikit_learn_on_every_case(fixture):
    worst = max(abs(score_with_spec(fixture['model'], c['text'], c['context']) - c['score']) for c in fixture['cases'])
    assert worst < TOLERANCE


def test_tokenizer_spec_matches_scikit_learn_on_edge_cases(fixture):
    analyzer = TfidfVectorizer(**TEXT_PARAMS).build_analyzer()
    for case in fixture['cases']:
        unigrams = [t for t in analyzer(case['text']) if ' ' not in t]
        assert unigrams == tokens(case['text']), case['text']


def test_contributions_sum_to_the_score(fixture):
    case = fixture['cases'][0]
    parts = contributions(fixture['model'], case['text'], case['context'])
    z = parts['intercept'] + sum(parts['words'].values()) + sum(parts['context'].values())
    assert math.isclose(z, parts['z'])
    assert abs(1 / (1 + math.exp(-z)) - case['score']) < TOLERANCE


def test_empty_and_unknown_text_score_from_context_alone(fixture):
    model = fixture['model']
    empty = next(c for c in fixture['cases'] if c['text'] == '')
    assert contributions(model, '', empty['context'])['words'] == {}
    assert abs(score_with_spec(model, '', empty['context']) - empty['score']) < TOLERANCE


def test_committed_fixture_is_current_and_synthetic():
    committed = json.loads(FIXTURE.read_text(encoding='utf-8'))
    assert committed['model']['trained_on']['note'] == 'synthetic text, no real leads'
    assert committed == json.loads(json.dumps(build_fixture(), ensure_ascii=False))  # regenerate with python -m leadml.export --fixture


def test_committed_context_fixture_is_current_and_synthetic():
    from leadml.export import CONTEXT_FIXTURE, build_context_fixture

    committed = json.loads(CONTEXT_FIXTURE.read_text(encoding='utf-8'))
    assert committed == json.loads(
        json.dumps(build_context_fixture(), ensure_ascii=False)
    )  # regenerate with python -m leadml.export --fixture


def test_fit_and_score_is_unchanged_by_the_fit_model_split():
    from leadml.models import fit_and_score

    texts = ['alpha bravo', 'alpha alpha', 'delta echo', 'echo echo delta', 'alpha delta', 'bravo bravo'] * 4
    ctx = [
        {
            'is_water_damage': i % 2,
            'is_general_fire_only': 0,
            'is_cad_feed': 0,
            'radio_age_min': i,
            'source_leads_60m': 0,
            'source_min_since_last': 0,
            'county_cat_leads_60m': 1,
            'county_cat_min_since_last': 3,
        }
        for i in range(len(texts))
    ]
    y = [i % 3 == 0 for i in range(len(texts))]
    _, direct = fit_and_score(texts, ctx, y, texts, ctx, use_text=True, use_context=True)
    fitted = fit_model(texts, ctx, y, use_text=True, use_context=True)
    assert direct == fitted.scores(texts, ctx)
