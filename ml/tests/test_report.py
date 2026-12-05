"""The report refuses misleading comparisons and builds from run records alone."""

import random
from pathlib import Path

import pytest

from leadml.evaluate import full_result
from leadml.report import build_report, same_data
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
    assert html.count('<svg') >= 8 and 'Figure 1.' in html and '<script' not in html
    monkeypatch.setattr('leadml.tracking.datetime', type('Frozen', (), {'now': staticmethod(lambda tz: _frozen(path))}))
    with pytest.raises(FileExistsError):
        write_run('001_x', snapshot, 'd1', {}, {}, runs)


def _frozen(path: Path):
    from datetime import UTC, datetime

    return datetime.strptime(path.name[:17], '%Y-%m-%dT%H%M%S').replace(tzinfo=UTC)
