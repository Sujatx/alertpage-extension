"""The report refuses misleading comparisons and builds from run records alone."""

import random
from pathlib import Path

import pytest

from leadml.evaluate import full_result
from leadml.report import PALETTE, build_report, model_styles, same_data
from leadml.tracking import write_run


def test_runs_on_different_data_never_share_a_figure():
    same_data([{'examples_digest': 'a'}, {'examples_digest': 'a'}])
    with pytest.raises(ValueError):
        same_data([{'examples_digest': 'a'}, {'examples_digest': 'b'}])


def test_report_builds_from_records_and_never_overwrites_a_run(tmp_path, monkeypatch):
    rng = random.Random(0)
    labels = [int(rng.random() < 0.1) for _ in range(300)]
    snapshot = tmp_path / 'snap.sqlite'
    snapshot.write_bytes(b'x')
    results = [
        full_result(labels, [y * 0.3 + rng.random() for y in labels], [1000] * 300, model_id=m, feature_set=None, slice=s, split=sp)
        for m in ('always_noise', 'text')
        for s in ('A', 'B')
        for sp in ('train', 'eval')
    ]
    comparisons = [{'slice': s, 'base': 'text', 'other': 'text', 'ap_diff': 0.0, 'ci95': [0.0, 0.0]} for s in ('A', 'B')]
    runs = tmp_path / 'runs'
    path = write_run(
        '001_x', snapshot, 'd1', {'reference_model': 'text'}, {}, runs, kind='evaluation', results=results, comparisons=comparisons,
        predictions={'text|A|eval': {'score': [0.1], 'label': [0]}}, predictions_dir=tmp_path / 'pred',
    )  # fmt: skip
    assert (tmp_path / 'pred' / path.with_suffix('.npz').name).exists()
    out = build_report(runs, tmp_path / 'report')
    html = Path(out).read_text(encoding='utf-8')
    assert (
        html.count('<svg') >= 8 and 'Figure 1.' in html and html.count('<script') == 1 and 'id="argus-anim"' in html
    )  # the one script is the pipeline animation
    monkeypatch.setattr('leadml.tracking.datetime', type('Frozen', (), {'now': staticmethod(lambda tz: _frozen(path))}))
    with pytest.raises(FileExistsError):
        write_run('001_x', snapshot, 'd1', {}, {}, runs)


def _frozen(path: Path):
    from datetime import UTC, datetime

    return datetime.strptime(path.name[:17], '%Y-%m-%dT%H%M%S').replace(tzinfo=UTC)


def test_report_refuses_runs_on_the_test_benchmark(tmp_path):
    import json

    from leadml.registry import canonical_sha256, load_registry

    registry = load_registry()
    bench = registry['benchmarks']['test-2026-12-06-16']
    bench['status'], bench['data'] = 'frozen', {'snapshot': 's', 'snapshot_sha256': 'h', 'examples_digest': 'd1', 'code_commit': 'c'}
    bench['data_sha256'] = canonical_sha256(bench['data'])
    (tmp_path / 'registry.json').write_text(json.dumps(registry), encoding='utf-8')
    runs = tmp_path / 'runs'
    runs.mkdir()
    record = {'schema_version': 2, 'experiment': 'x', 'kind': 'evaluation', 'created_at': 'z', 'examples_digest': 'd1', 'results': []}
    (runs / 'r.json').write_text(json.dumps(record), encoding='utf-8')
    with pytest.raises(SystemExit, match='held-out test'):
        build_report(runs, tmp_path / 'report', tmp_path / 'registry.json')


def test_tuning_runs_do_not_use_up_model_colours():
    tuning = {'kind': 'tuning', 'results': [{'model_id': f'setting {i}'} for i in range(len(PALETTE) + 3)]}
    evaluation = {'kind': 'evaluation', 'results': [{'model_id': 'text'}]}
    assert list(model_styles([evaluation, tuning])) == ['text']
