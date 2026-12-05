"""The held-out test benchmark: its window matches config, its definition cannot drift, and nothing is chosen on it."""

import copy
from datetime import UTC, datetime

from leadml import config
from leadml.registry import canonical_sha256, load_registry, problems, role

TEST_ID = 'test-2026-12-06-16'


def test_window_in_config_matches_the_frozen_definition():
    window = load_registry()['benchmarks'][TEST_ID]['definition']['window_utc']
    assert window == {'start': f'{config.TEST_START}T00:00:00Z', 'end_exclusive': f'{config.TEST_END}T00:00:00Z'}
    assert config.TEST_START_MS == int(datetime(2026, 12, 6, tzinfo=UTC).timestamp() * 1000)
    assert config.SQL_PARAMS['test_start_ms'] == config.TEST_START_MS
    assert config.VALIDATION_START < config.TEST_START  # development ends before the test window starts


def test_development_benchmark_is_unchanged_and_test_benchmark_has_no_data():
    registry = load_registry()
    dev, test = registry['benchmarks']['bench-2026-12-05'], registry['benchmarks'][TEST_ID]
    assert role(dev) == 'development' and dev['examples_digest'] == '2011e9767ba8a4a4'
    assert role(test) == 'test' and test['status'] == 'defined' and test['data'] is None


def test_definition_change_or_early_data_is_refused():
    registry = load_registry()
    changed = copy.deepcopy(registry)
    changed['benchmarks'][TEST_ID]['definition']['window_utc']['end_exclusive'] = '2026-12-18T00:00:00Z'
    assert problems(changed) == [f'{TEST_ID}: definition changed after it was frozen']
    early = copy.deepcopy(registry)
    early['benchmarks'][TEST_ID]['data'] = {'examples_digest': 'x'}
    assert problems(early) == [f'{TEST_ID}: data recorded while status is defined']


def test_frozen_benchmark_needs_complete_hashed_data():
    registry = load_registry()
    bench = registry['benchmarks'][TEST_ID]
    bench['status'] = 'frozen'
    bench['data'] = {'snapshot': 's', 'snapshot_sha256': 'h', 'examples_digest': 'd', 'code_commit': 'c'}
    assert problems(registry)  # no data_sha256 yet
    bench['data_sha256'] = canonical_sha256(bench['data'])
    assert problems(registry) == []


def test_candidate_cannot_be_chosen_on_the_test_benchmark():
    registry = load_registry()
    registry['candidates'][0]['benchmark'] = TEST_ID
    assert problems(registry) == [f'argus-0.1: evidence must come from a development benchmark, not {TEST_ID}']
