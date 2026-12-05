"""Experiment 003: do point-in-time context features add value beyond text?

Feature set v1 (leadml.features.FEATURES): category flags, radio age, recent leads from the same
source and same county+category. Models (leadml.models, fixed parameters): text only, context only,
text + context; context built with visibility 'own' (same dispatcher) and 'all' (both dispatchers).
Two slices as in 002 so a gain must repeat: A trains 18-24 Nov and scores 25-30 Nov; B trains
18-30 Nov and scores the validation days. Also a leakage spot check on real data.
Schema-2 re-run of 2026-12-05T171144 (same models, same numbers, plus train scores, curves and intervals).

    uv run python experiments/003_context_features.py
"""

import random

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import RANDOM_SEED
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.evaluate import bootstrap_ap_difference, full_result
from leadml.features import FEATURES, build_features, load_context
from leadml.models import LOGREG_PARAMS, TEXT_PARAMS, fit_and_score
from leadml.split import chronological_split
from leadml.tracking import write_run

SLICE_A_START = '2026-11-25'
LEAKAGE_SAMPLE = 200
PARAMS = {
    'features': list(FEATURES),
    'text': {k: list(v) if isinstance(v, tuple) else v for k, v in TEXT_PARAMS.items()},
    'logistic_regression': LOGREG_PARAMS,
    'slices': {'A': f'train before {SLICE_A_START}, score until validation', 'B': 'train before validation, score validation'},
    'reference_model': 'text+context_all',
}
SUPERSEDES = '2026-12-05T171144-003_context_features.json'
MODELS = {  # name -> (use_text, use_context, visibility)
    'text': (True, False, None),
    'context_own': (False, True, 'own'),
    'context_all': (False, True, 'all'),
    'text+context_own': (True, True, 'own'),
    'text+context_all': (True, True, 'all'),
}


def main() -> None:
    snapshot = latest_snapshot()
    con, digest, results = build(snapshot)
    if failed := failed_checks(results):
        raise SystemExit(f'dataset rejected: {failed}')
    try:
        rows = load_examples(con)
        views, leads = load_context(con)
    finally:
        con.close()

    features = {vis: build_features(rows, views, leads, vis) for vis in ('own', 'all')}
    by_id = {vis: {r['decision_event_id']: f for r, f in zip(rows, feats, strict=True)} for vis, feats in features.items()}

    # Leakage spot check on real data: history cut at predicted_at must give the same features.
    sample = random.Random(RANDOM_SEED).sample(rows, LEAKAGE_SAMPLE)
    leak_free = all(
        build_features([r], [v for v in views if v.viewed_at < r['predicted_at']], leads, vis)[0] == by_id[vis][r['decision_event_id']]
        for r in sample
        for vis in ('own', 'all')
    )
    if not leak_free:
        raise SystemExit('leakage spot check failed')

    train_all, valid = chronological_split(rows)
    a_train, a_score = chronological_split(train_all, SLICE_A_START)
    slices = {'A': (a_train, a_score), 'B': (train_all, valid)}

    metrics = {'leakage_spot_check': {'sampled': LEAKAGE_SAMPLE, 'passed': leak_free}}
    results, comparisons, predictions = [], [], {}
    for slice_name, (train, scored) in slices.items():
        eval_scores = {}
        for model_name, (use_text, use_context, vis) in MODELS.items():
            ctx = by_id[vis or 'all']
            train_scores, scores = fit_and_score(
                [r['transcript'] for r in train],
                [ctx[r['decision_event_id']] for r in train],
                [r['label'] for r in train],
                [r['transcript'] for r in scored],
                [ctx[r['decision_event_id']] for r in scored],
                use_text=use_text,
                use_context=use_context,
            )
            eval_scores[model_name] = scores
            for split, rows_, s in (('train', train, train_scores), ('eval', scored, scores)):
                labels = [r['label'] for r in rows_]
                results.append(
                    full_result(
                        labels,
                        s,
                        [r['handling_ms'] for r in rows_],
                        model_id=model_name,
                        feature_set=f'v1-{vis}' if vis else None,
                        slice=slice_name,
                        split=split,
                    )
                )
                predictions[f'{model_name}|{slice_name}|{split}'] = {'lead_id': [r['lead_id'] for r in rows_], 'label': labels, 'score': s}
        labels = [r['label'] for r in scored]
        comparisons += [
            {
                'slice': slice_name,
                'base': 'text',
                'other': m,
                **bootstrap_ap_difference(labels, eval_scores['text'], eval_scores[m], seed=RANDOM_SEED),
            }
            for m in MODELS
            if m.startswith('text+')
        ]

    path = write_run(
        '003_context_features',
        snapshot,
        digest,
        PARAMS,
        metrics,
        kind='evaluation',
        results=results,
        comparisons=comparisons,
        predictions=predictions,
        supersedes=SUPERSEDES,
    )
    print(f'run record: {path.name}  leakage spot check: passed on {LEAKAGE_SAMPLE} examples x 2 visibilities')
    print(f'{"slice:model [split]":30} {"AP":>6} {"AP 95% CI":>16} {"ROC":>6}  cleared at recall 100% / 99% / 95% (missed)')
    for m in results:
        ops = ' / '.join(f'{op["leads_cleared_share"]:.0%} ({op["missed"]})' for op in m['operating_points'])
        name = f'{m["slice"]}:{m["model_id"]} [{m["split"]}]'
        print(f'{name:30} {m["average_precision"]:6.3f} {str(m["average_precision_ci95"]):>16} {m["roc_auc"]:6.3f}  {ops}')
    for c in comparisons:
        print(f'{c["slice"]}: AP gain of {c["other"]} over text {c["ap_diff"]:+.3f}, 95% interval {c["ci95"]}')


if __name__ == '__main__':
    main()
