"""The Argus model registry (ml/registry.json): named candidates and releases, kept apart from experiment runs.

A run (ml/runs/) is one execution of an experiment and keeps its own identifier. A candidate (argus-0.N) names
one model recipe and points at the run result that is its evidence. A release (argus-N.M, N >= 1) is a trained
model registered from a clean commit with its artifact hash. Every entry names a benchmark (pinned snapshot,
examples digest and split); only entries on the same benchmark are compared. docs/decisions/ADR-0018.
"""

import json
import re
from pathlib import Path

from leadml.config import REGISTRY_FILE, RUNS_DIR


def load_registry(path: Path = REGISTRY_FILE) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def problems(registry: dict, runs_dir: Path = RUNS_DIR) -> list[str]:
    """Everything that makes an entry unfair or unreproducible; empty when the registry is sound."""
    family = registry['family']['id']
    patterns = {'candidates': rf'{family}-0\.[1-9]\d*', 'releases': rf'{family}-[1-9]\d*\.\d+'}
    out, seen = [], set()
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
