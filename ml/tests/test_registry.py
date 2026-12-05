"""The Argus registry only names models whose evidence is on its benchmark; releases need clean provenance."""

import copy
import json

from leadml.registry import load_registry, problems
from leadml.report import with_candidates


def test_registry_in_git_is_sound():
    assert problems(load_registry()) == []


def _setup(tmp_path, **run_fields):
    run = {
        'snapshot_sha256': 's', 'examples_digest': 'd', 'git_dirty': True,
        'results': [{'model_id': 'text', 'slice': 'B', 'split': 'eval'}], **run_fields,
    }  # fmt: skip
    (tmp_path / 'r.json').write_text(json.dumps(run), encoding='utf-8')
    entry = {'id': 'argus-0.1', 'name': 'Argus 0.1', 'model_id': 'text', 'benchmark': 'b', 'evidence_run': 'r.json', 'slices': ['B']}
    bench = {'snapshot_sha256': 's', 'examples_digest': 'd', 'split': {'validation_start': 'v', 'slice_a_start': 'a'}}
    return {'family': {'id': 'argus'}, 'benchmarks': {'b': bench}, 'candidates': [entry], 'releases': []}


def test_candidate_on_other_data_or_split_is_refused(tmp_path):
    registry = _setup(tmp_path)
    assert problems(registry, tmp_path) == []
    assert problems(_setup(tmp_path, examples_digest='other'), tmp_path) == ['argus-0.1: run examples_digest differs from benchmark b']
    assert problems(_setup(tmp_path, split={'validation_start': 'x', 'slice_a_start': 'a'}), tmp_path)
    registry = _setup(tmp_path)  # rewrite the run file the calls above replaced
    registry['candidates'][0]['slices'] = ['A']
    assert problems(registry, tmp_path) == ['argus-0.1: no eval result for text on slice A']


def test_version_numbers_are_reserved_for_clean_releases(tmp_path):
    registry = _setup(tmp_path)
    registry['candidates'][0]['id'] = 'argus-1.0'  # a candidate may not take a release number
    assert problems(registry, tmp_path)
    release = copy.deepcopy(_setup(tmp_path)['candidates'][0]) | {'id': 'argus-1.0'}
    registry = _setup(tmp_path) | {'releases': [release]}
    assert problems(registry, tmp_path) == ['argus-1.0: a release needs a clean commit and model_sha256']


def test_only_the_evidence_run_is_relabelled():
    registry = {'candidates': [{'id': 'argus-0.1', 'model_id': 'text', 'evidence_run': 'r.json'}]}
    run = {'file': 'r.json', 'results': [{'model_id': 'text'}], 'comparisons': [{'base': 'text', 'other': 'x'}], 'params': {}}
    other = {**run, 'file': 'other.json'}
    shown, kept = with_candidates([run, other], registry)
    assert shown['results'][0]['model_id'] == 'argus-0.1' and shown['comparisons'][0]['base'] == 'argus-0.1'
    assert kept['results'][0]['model_id'] == 'text' and run['results'][0]['model_id'] == 'text'
