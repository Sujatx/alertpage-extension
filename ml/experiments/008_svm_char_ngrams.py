"""Experiment 008: do a linear SVM and/or character n-grams beat the defaults for the deployable recipe?

Same discipline as 007 (kept intact; see its record for comparison). Recipe family: TF-IDF text + the 8 v1 context
features at `own` visibility. Context is fixed; the 2 x 2 changes the text features (words vs characters) and the
classifier (logistic regression vs linear SVM). No grid and no tuning: every setting is a standard default.
  * Folds: the same 3 rolling-origin folds inside 18-30 Nov as 007, training only on leads already dispositioned.
  * Winner rule (user, 2026-12-06, Q-45): the challenger with the highest mean fold AP. No simplest-wins tie-break.
  * Confirmation: ONE scoring of 1-5 Dec (B) of the winner against the defaults, with 007's three criteria.
  * Held-out test window: never loaded (asserted).

    uv run python experiments/008_svm_char_ngrams.py
"""

import glob
import json
import sys

import numpy as np
from sklearn.metrics import average_precision_score
from sklearn.svm import LinearSVC

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import RANDOM_SEED, RUNS_DIR, TEST_START_MS, VALIDATION_START
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.evaluate import bootstrap_ap_difference, full_result
from leadml.features import build_features, load_context
from leadml.models import LOGREG_PARAMS, TEXT_PARAMS, fit_and_score
from leadml.registry import load_registry
from leadml.report import junk_cleared
from leadml.split import chronological_split, labelled_before, rolling_origin_folds
from leadml.tracking import write_run

BENCHMARK = 'bench-2026-12-05'
VISIBILITY = 'own'
FOLD_BOUNDARIES = ['2026-11-24', '2026-11-26', '2026-11-28', VALIDATION_START]  # same folds as 007
CHAR_TEXT = TEXT_PARAMS | {'analyzer': 'char_wb', 'ngram_range': (2, 5)}  # inside word boundaries, 2-5 characters
SVM = {'C': 1.0, 'class_weight': 'balanced', 'max_iter': 20000, 'random_state': RANDOM_SEED}
DEFAULTS = 'LR + words (defaults)'
RECIPES = {  # name -> (text params, classifier factory: None = the shared logistic regression)
    DEFAULTS: (TEXT_PARAMS, None),
    'LR + characters': (CHAR_TEXT, None),
    'SVM + words': (TEXT_PARAMS, lambda: LinearSVC(**SVM)),
    'SVM + characters': (CHAR_TEXT, lambda: LinearSVC(**SVM)),
}
CRITERIA = [  # fixed before any run; strings stay short because run records refuse long text
    '1: B paired AP difference (winner - defaults) has a 95% lower bound above 0',
    '2: fold AP gain positive in at least 2 of 3 folds',
    '3: junk cleared at 95% recall on B not lower than defaults',
]
PARAMS = {
    'benchmark': BENCHMARK,
    'base_model': 'text+context_own',
    'visibility': VISIBILITY,
    'fold_boundaries': FOLD_BOUNDARIES,
    'recipes': {
        name: {
            'analyzer': t.get('analyzer', 'word'),
            'ngram_range': list(t['ngram_range']),
            'min_df': t['min_df'],
            'classifier': 'svm' if f else 'lr',
        }
        for name, (t, f) in RECIPES.items()
    },
    'logistic_regression': {k: v for k, v in LOGREG_PARAMS.items()},
    'linear_svm': SVM,
    'selection': 'challenger with the highest mean fold AP; no tie-break',
    'success_criteria_adopt_if_all': CRITERIA,
    'label_rule': 'training rows must be opened AND dispositioned before the scoring period starts',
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

    def score(train, scored, name):
        text_params, factory = RECIPES[name]
        return fit_and_score(
            [r['transcript'] for r in train], [ctx[r['decision_event_id']] for r in train], [r['label'] for r in train],
            [r['transcript'] for r in scored], [ctx[r['decision_event_id']] for r in scored],
            use_text=True, use_context=True, text_params=text_params, classifier=factory() if factory else None,
        )[1]  # fmt: skip

    # Stage 1: all four recipes on the folds. Nothing from 1-5 Dec is used here.
    folds = rolling_origin_folds(rows, FOLD_BOUNDARIES)  # the last fold ends at VALIDATION_START
    fold_labels = [[r['label'] for r in sc] for _, sc in folds]
    fold_scores = {}
    for name in RECIPES:
        fold_scores[name] = [score(tr, sc, name) for tr, sc in folds]
        print(
            f'{name:22} fold AP',
            [round(float(average_precision_score(y, s)), 4) for y, s in zip(fold_labels, fold_scores[name], strict=True)],
            flush=True,
        )
    fold_ap = {n: [float(average_precision_score(y, s)) for y, s in zip(fold_labels, fold_scores[n], strict=True)] for n in RECIPES}
    mean_ap = {n: float(np.mean(a)) for n, a in fold_ap.items()}
    winner = max((n for n in RECIPES if n != DEFAULTS), key=mean_ap.get)
    print(f'winner (highest mean fold AP among challengers): {winner}')

    # Stage 2: the single confirmation on B. The winner is already fixed above.
    train_all, valid = chronological_split(rows)
    train_b = labelled_before(train_all, VALIDATION_START)
    y_b, handling_b = [r['label'] for r in valid], [r['handling_ms'] for r in valid]
    b_scores = {n: score(train_b, valid, n) for n in (DEFAULTS, winner)}

    results, predictions = [], {}
    for n, s in b_scores.items():
        results.append(full_result(y_b, s, handling_b, model_id=n, feature_set='text+context_own', slice='B', split='eval'))
        predictions[f'{n}|B|eval'] = {'lead_id': [r['lead_id'] for r in valid], 'label': y_b, 'score': s}
    for i, ((_, sc), y) in enumerate(zip(folds, fold_labels, strict=True)):
        handling = [r['handling_ms'] for r in sc]
        for n in RECIPES:
            results.append(
                full_result(y, fold_scores[n][i], handling, model_id=n, feature_set='text+context_own', slice=f'fold{i + 1}', split='eval')
            )
    comparisons = [
        {'slice': 'B', 'base': DEFAULTS, 'other': winner, **bootstrap_ap_difference(y_b, b_scores[DEFAULTS], b_scores[winner], seed=RANDOM_SEED)},
    ] + [  # fold-level paired differences of every challenger, for the record (not used for the decision)
        {'slice': f'fold{i + 1}', 'base': DEFAULTS, 'other': n, **bootstrap_ap_difference(y, fold_scores[DEFAULTS][i], fold_scores[n][i], seed=RANDOM_SEED)}
        for i, y in enumerate(fold_labels)
        for n in RECIPES
        if n != DEFAULTS
    ]  # fmt: skip

    op = {r['model_id']: next(o for o in r['operating_points'] if o['recall_target'] == 0.95) for r in results if r['slice'] == 'B'}
    gains = [fold_ap[winner][i] - fold_ap[DEFAULTS][i] for i in range(len(folds))]
    verdict = {
        'winner': winner,
        'b_ap_gain': comparisons[0]['ap_diff'],
        'b_ci95': comparisons[0]['ci95'],
        'c1_lower_bound_above_0': comparisons[0]['ci95'][0] > 0,
        'fold_ap_gains': [round(g, 4) for g in gains],
        'c2_positive_in_2_of_3_folds': sum(g > 0 for g in gains) >= 2,
        'junk_cleared_95_defaults': round(junk_cleared(op[DEFAULTS]), 4),
        'junk_cleared_95_winner': round(junk_cleared(op[winner]), 4),
        'c3_junk_cleared_not_lower': junk_cleared(op[winner]) >= junk_cleared(op[DEFAULTS]),
    }
    verdict['adopt'] = all(v for k, v in verdict.items() if k.startswith('c'))
    metrics = {
        'fold_ap': {n: [round(a, 4) for a in aps] for n, aps in fold_ap.items()},
        'mean_fold_ap': {n: round(m, 4) for n, m in mean_ap.items()},
        'verdict': verdict,
    }
    path = write_run(
        '008_svm_char_ngrams', snapshot, digest, PARAMS, metrics, kind='recipe_comparison', results=results, comparisons=comparisons, predictions=predictions
    )  # fmt: skip
    print(f'run record: {path.name}')
    print(json.dumps(verdict, indent=2))
    for r in results:
        if r['slice'] == 'B':
            o = {x['recall_target']: x for x in r['operating_points']}
            print(
                f'B {r["model_id"]:22} AP {r["average_precision"]:.4f} {r["average_precision_ci95"]} ROC {r["roc_auc"]:.4f} missed@95 {o[0.95]["missed"]}/{r["positives"]}'
            )
    old = sorted(glob.glob(str(RUNS_DIR / '*007_text_tuning.json')))
    if old:
        prev = next(x for x in json.load(open(old[0], encoding='utf-8'))['results'] if x['model_id'] == 'defaults' and x['slice'] == 'B')
        print(f'reproduction: 007 defaults on B AP {prev["average_precision"]} vs here {results[0]["average_precision"]}')


if __name__ == '__main__':
    sys.exit(main())
