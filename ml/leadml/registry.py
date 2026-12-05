"""The Argus model registry (ml/registry.json): named candidates and releases, kept apart from experiment runs.

A run (ml/runs/) is one execution of an experiment and keeps its own identifier. A candidate (argus-0.N) names
one model recipe and points at the run result that is its evidence. A release (argus-N.M, N >= 1) is a trained
model registered from a clean commit with its artifact hash. Every entry names a benchmark (pinned snapshot,
examples digest and split); only entries on the same benchmark are compared. docs/decisions/ADR-0018.

Benchmarks have a role: development (the default; slices A and B) or test (held out, ADR-0019). A test
benchmark's definition is hashed when it is defined and its data hashed when it is frozen, so neither can
change unnoticed. Candidates and releases are chosen on development benchmarks only.
"""

import hashlib
import json
import re
from pathlib import Path

from leadml.config import REGISTRY_FILE, RUNS_DIR

DATA_FIELDS = ('snapshot', 'snapshot_sha256', 'examples_digest', 'code_commit')  # recorded when a test benchmark is frozen


def load_registry(path: Path = REGISTRY_FILE) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def role(benchmark: dict) -> str:
    return benchmark.get('role', 'development')  # bench-2026-12-05 predates roles and stays as written


def _test_benchmark_problems(bid: str, bench: dict) -> list[str]:
    out = []
    if canonical_sha256(bench['definition']) != bench['definition_sha256']:
        out.append(f'{bid}: definition changed after it was frozen')
    if bench['status'] == 'defined' and bench['data'] is not None:
        out.append(f'{bid}: data recorded while status is defined')
    elif bench['status'] == 'frozen':
        data = bench['data'] or {}
        if any(not data.get(k) for k in DATA_FIELDS) or canonical_sha256(data) != bench.get('data_sha256'):
            out.append(f'{bid}: a frozen benchmark needs {", ".join(DATA_FIELDS)} and a matching data_sha256')
    elif bench['status'] not in ('defined', 'frozen'):
        out.append(f'{bid}: status must be defined or frozen')
    return out


def problems(registry: dict, runs_dir: Path = RUNS_DIR) -> list[str]:
    """Everything that makes an entry unfair, unreproducible or test-contaminated; empty when the registry is sound."""
    out = []
    for bid, bench in registry['benchmarks'].items():
        if role(bench) == 'test':
            out += _test_benchmark_problems(bid, bench)
        elif role(bench) != 'development':
            out.append(f'{bid}: role must be development or test')
    family = registry['family']['id']
    patterns = {'candidates': rf'{family}-0\.[1-9]\d*', 'releases': rf'{family}-[1-9]\d*\.\d+'}
    seen = set()
    for kind, pattern in patterns.items():
        for entry in registry[kind]:
            eid = entry['id']
            if not re.fullmatch(pattern, eid):
                out.append(f'{eid}: {kind} ids must match {pattern}')
            if eid in seen:
                out.append(f'{eid}: id used twice')
            seen.add(eid)
            bench = registry['benchmarks'].get(entry['benchmark'])
            path = runs_dir / entry['evidence_run']
            if bench is None or not path.exists():
                out.append(f'{eid}: unknown benchmark or missing run {entry["evidence_run"]}')
                continue
            if role(bench) != 'development':
                out.append(f'{eid}: evidence must come from a development benchmark, not {entry["benchmark"]}')
                continue
            run = json.loads(path.read_text(encoding='utf-8'))
            for key in ('snapshot_sha256', 'examples_digest'):
                if run[key] != bench[key]:
                    out.append(f'{eid}: run {key} differs from benchmark {entry["benchmark"]}')
            if run.get('split', bench['split']) != bench['split']:  # runs before 2026-12-05 did not record the split
                out.append(f'{eid}: run split differs from benchmark {entry["benchmark"]}')
            found = {(r['model_id'], r['slice']) for r in run['results'] if r['split'] == 'eval'}
            out += [
                f'{eid}: no eval result for {entry["model_id"]} on slice {s}'
                for s in entry['slices']
                if (entry['model_id'], s) not in found
            ]
            if kind == 'releases' and (run.get('git_dirty', True) or not entry.get('model_sha256')):
                out.append(f'{eid}: a release needs a clean commit and model_sha256')
    return out
