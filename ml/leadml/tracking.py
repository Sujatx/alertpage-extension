"""Run records: one JSON per experiment run in ml/runs/, enough to reproduce it, no data content.

Schema 2 (docs/architecture/ml-pipeline.md section 6): `results` holds one entry per (model, slice, split)
from evaluate.full_result; `comparisons` holds paired differences. Records are never overwritten or
deleted: a re-run writes a new file and names the one it replaces in `supersedes`. Per-lead scores go to
PREDICTIONS_DIR (local only) and the record keeps the file name and hash. `split` (added 2026-12-05, absent
in earlier records) holds the split dates from config, so a run can be matched to a registry benchmark.
"""

import hashlib
import io
import json
import subprocess
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import numpy as np

from leadml.config import PREDICTIONS_DIR, REPO_ROOT, RUNS_DIR, SLICE_A_START, VALIDATION_START

SCHEMA_VERSION = 2

MAX_TEXT = 120  # longer strings are refused: run records never carry transcript, note or chat text


def _check_no_content(value: object, path: str = '') -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _check_no_content(v, f'{path}.{k}')
    elif isinstance(value, list | tuple):
        for i, v in enumerate(value):
            _check_no_content(v, f'{path}[{i}]')
    elif isinstance(value, str) and len(value) > MAX_TEXT:
        raise ValueError(f'run record field {path} looks like content ({len(value)} chars)')
    elif not isinstance(value, str | int | float | bool | type(None)):
        raise TypeError(f'run record field {path} has type {type(value).__name__}')


def _git(*args: str) -> str:
    return subprocess.run(['git', *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()


def write_run(
    experiment: str,
    snapshot: Path,
    digest: str,
    params: dict,
    metrics: dict,
    runs_dir: Path = RUNS_DIR,
    *,
    kind: str = 'analysis',
    results: list[dict] | None = None,
    comparisons: list[dict] | None = None,
    predictions: dict[str, dict[str, list]] | None = None,
    supersedes: str | None = None,
    predictions_dir: Path = PREDICTIONS_DIR,
) -> Path:
    """Write runs/<UTC time>-<experiment>.json (refusing to overwrite) and return its path.

    kind: 'evaluation', 'learning_curve', 'ablation' or 'analysis'; the report picks figures by it.
    predictions: {name: {column: values}} saved as <run>.npz in predictions_dir, e.g. lead_id/label/score.
    """
    created_at = datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
    stem = f'{created_at[:19].replace(":", "")}-{experiment}'
    predictions_file = None
    if predictions:
        buffer = io.BytesIO()
        np.savez_compressed(buffer, **{f'{name}/{col}': np.asarray(v) for name, cols in predictions.items() for col, v in cols.items()})
        predictions_dir.mkdir(parents=True, exist_ok=True)
        with (predictions_dir / f'{stem}.npz').open('xb') as f:
            f.write(buffer.getvalue())
        predictions_file = {'name': f'{stem}.npz', 'sha256': hashlib.sha256(buffer.getvalue()).hexdigest()}
    record = {
        'schema_version': SCHEMA_VERSION,
        'experiment': experiment,
        'kind': kind,
        'created_at': created_at,
        'supersedes': supersedes,
        'snapshot': snapshot.name,
        'snapshot_sha256': hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        'examples_digest': digest,
        'split': {'validation_start': VALIDATION_START, 'slice_a_start': SLICE_A_START},
        'git_commit': _git('rev-parse', 'HEAD'),
        'git_dirty': bool(_git('status', '--porcelain', '--', 'ml')),
        'python': sys.version.split()[0],
        'packages': {p: version(p) for p in ('scikit-learn', 'scipy', 'numpy')},
        'params': params,
        'metrics': metrics,
        'results': results or [],
        'comparisons': comparisons or [],
        'predictions_file': predictions_file,
    }
    _check_no_content(record)
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f'{stem}.json'
    with path.open('x', encoding='utf-8') as f:  # never overwrite a run
        f.write(json.dumps(record, indent=2) + '\n')
    return path
