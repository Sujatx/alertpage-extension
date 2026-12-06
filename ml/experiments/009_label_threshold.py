"""Experiment 009: what would a "likely spam" label cost at each safety level, with the cutoff set on earlier data?

Use case (user, 2026-12-06): Argus only puts a label on the lead heading; it never reorders or hides. A wrong
"spam" label on an important lead is the costly error, so the cutoff is a safety level: the share of important
leads that must stay unlabelled (recall). Model: the unregistered deployable baseline (Text + context (own),
defaults), refit exactly as in 007/008.
  * In-sample: cutoff read off the scored days themselves (optimistic; what earlier reports showed).
  * Transferred (the honest one): cutoff read off the three rolling-origin folds inside 18-30 Nov (scores from
    models trained only on earlier days), then applied unchanged to 1-5 Dec (B), as a live label would be.
Nothing is tuned; no model choice depends on B. Held-out test window: never loaded (asserted).

    uv run python experiments/009_label_threshold.py
"""

import sys

import numpy as np

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import TEST_START_MS, VALIDATION_START
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.evaluate import miss_rate_upper_bound
from leadml.features import build_features, load_context
from leadml.models import fit_and_score
from leadml.registry import load_registry
from leadml.split import chronological_split, labelled_before, rolling_origin_folds
from leadml.tracking import write_run

BENCHMARK = 'bench-2026-12-05'
VISIBILITY = 'own'
FOLD_BOUNDARIES = ['2026-11-24', '2026-11-26', '2026-11-28', VALIDATION_START]  # same folds as 007/008
SAFETY_LEVELS = (1.0, 0.99, 0.98, 0.95, 0.90)  # share of important leads that stay unlabelled
SUPERSEDES = (
    '2026-12-06T070808-009_label_threshold.json'  # first run compared scores to a 6-decimal rounded cutoff: in-sample rows off by 1-2 leads
)
PARAMS = {
    'benchmark': BENCHMARK,
    'model': 'text+context_own, defaults (as 007/008)',
    'visibility': VISIBILITY,
    'fold_boundaries': FOLD_BOUNDARIES,
    'safety_levels': list(SAFETY_LEVELS),
    'cutoff_rule': 'label spam when score < the lowest-allowed important-lead score at the safety level; ties stay unlabelled',
    'label_rule': 'training rows must be opened AND dispositioned before the scoring period starts',
}


def cutoff(scores: np.ndarray, labels: np.ndarray, safety: float) -> float:
    """Same rule as leadml.evaluate.cleared_at_recall: allow (1 - safety) of the important leads below the cutoff."""
    positives = np.sort(scores[labels == 1])
    return float(positives[int((1 - safety) * len(positives) + 1e-9)])


def row(safety: float, labelled: np.ndarray, labels: np.ndarray) -> dict:
    """Numbers for one safety level, given which scored leads would carry the label."""
    positives, junk = int(labels.sum()), int((labels == 0).sum())
    missed = int((labelled & (labels == 1)).sum())
    return {
        'safety_level': safety,
        'leads_labelled': int(labelled.sum()),
        'leads_labelled_share': round(float(labelled.mean()), 4),
        'junk_labelled_share': round(int((labelled & (labels == 0)).sum()) / junk, 4),
        'important_mislabelled': missed,
        'important_total': positives,
        'important_mislabelled_upper_95': round(miss_rate_upper_bound(missed, positives), 4),
    }


def main() -> None:
    snapshot = latest_snapshot()
    con, digest, checks = build(snapshot)
    if failed := failed_checks(checks):
        raise SystemExit(f'dataset rejected: {failed}')
    if digest != load_registry()['benchmarks'][BENCHMARK]['examples_digest']:
        raise SystemExit(f'examples digest {digest} is not benchmark {BENCHMARK}')
    try:
        rows = load_examples(con)
        views, leads = load_context(con)
    finally:
        con.close()
    assert max(r['predicted_at'] for r in rows) < TEST_START_MS, 'a test-window lead was loaded'
    ctx = {r['decision_event_id']: f for r, f in zip(rows, build_features(rows, views, leads, VISIBILITY), strict=True)}

    def score(train, scored):
        return fit_and_score(
            [r['transcript'] for r in train], [ctx[r['decision_event_id']] for r in train], [r['label'] for r in train],
            [r['transcript'] for r in scored], [ctx[r['decision_event_id']] for r in scored],
            use_text=True, use_context=True,
        )[1]  # fmt: skip

    folds = rolling_origin_folds(rows, FOLD_BOUNDARIES)  # earlier days only; nothing from 1-5 Dec
    fold_scores = np.concatenate([score(tr, sc) for tr, sc in folds])
    fold_labels = np.concatenate([[r['label'] for r in sc] for _, sc in folds])
    train_all, valid = chronological_split(rows)
    b_scores = np.array(score(labelled_before(train_all, VALIDATION_START), valid))
    b_labels = np.array([r['label'] for r in valid])

    in_sample, transferred = [], []
    for safety in SAFETY_LEVELS:
        in_sample.append(row(safety, b_scores < cutoff(b_scores, b_labels, safety), b_labels))
        t = cutoff(fold_scores, fold_labels, safety)
        transferred.append(row(safety, b_scores < t, b_labels) | {'cutoff_from_folds': round(t, 6)})
    metrics = {
        'scored_days': '2026-12-01 to 2026-12-05',
        'leads': len(b_labels),
        'fold_leads_for_cutoff': len(fold_labels),
        'fold_important_for_cutoff': int(fold_labels.sum()),
        'in_sample_cutoff': in_sample,
        'transferred_cutoff': transferred,
    }
    path = write_run('009_label_threshold', snapshot, digest, PARAMS, metrics, kind='analysis', supersedes=SUPERSEDES)
    print(f'run record: {path.name}')
    for name, table in (('in-sample cutoff (optimistic)', in_sample), ('cutoff from earlier folds', transferred)):
        print(name)
        for r in table:
            print(
                f'  safety {r["safety_level"]:.2f}: labelled {r["leads_labelled"]:4d} ({r["leads_labelled_share"]:.1%}) '
                f'junk labelled {r["junk_labelled_share"]:.1%}  important mislabelled {r["important_mislabelled"]}/{r["important_total"]} '
                f'(up to {r["important_mislabelled_upper_95"]:.1%})'
            )


if __name__ == '__main__':
    sys.exit(main())
