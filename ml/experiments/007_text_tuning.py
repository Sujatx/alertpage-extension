"""Experiment 007: is the untuned deployable recipe (text + own context) leaving easy gains?

Plan approved 2026-12-06. Success criteria were fixed before any run (see CRITERIA below).
  * Recipe: TF-IDF text + the 8 v1 context features at `own` visibility, logistic regression (Argus-style
    pipeline, `text+context_own`). Only text and regression settings are tuned; context stays fixed.
  * Selection: exhaustive grid scored on three rolling-origin folds inside 18-30 Nov (expanding window,
    train strictly earlier than scored, only leads whose disposition was already submitted). Winner = best mean
    fold AP; any configuration within one standard error of the best counts as tied and the simplest wins.
  * Confirmation: ONE scoring of 1-5 Dec ("B", train 18-30 Nov) of the winner against the defaults. B is a
    comparison set (it chose Argus 0.1), not the frozen test; the winner is chosen blind to it.
  * Held-out test window: never loaded (examples stop at TEST_START; asserted).

    uv run python experiments/007_text_tuning.py
"""

import glob
import itertools
import json
import statistics
import sys

import numpy as np
from sklearn.metrics import average_precision_score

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
FOLD_BOUNDARIES = ['2026-11-24', '2026-11-26', '2026-11-28', VALIDATION_START]  # fold i scores [b_i, b_i+1)
GRID = {
    'ngram_range': [(1, 1), (1, 2), (1, 3)],
    'min_df': [2, 3, 5],
    'C': [0.03, 0.1, 0.3, 1, 3, 10],
    'class_weight': ['balanced', None],
}
BASELINE = {'ngram_range': TEXT_PARAMS['ngram_range'], 'min_df': TEXT_PARAMS['min_df'], 'C': LOGREG_PARAMS['C'], 'class_weight': 'balanced'}
CRITERIA = [  # fixed before any run; each string stays short because run records refuse long text
    '1: B paired AP difference (tuned - defaults) has a 95% lower bound above 0',
    '2: fold AP gain positive in at least 2 of 3 folds',
    '3: junk cleared at 95% recall on B not lower than defaults',
    '4: winner not on a grid edge (otherwise extend the grid in a new run)',
]
PARAMS = {
    'benchmark': BENCHMARK,
    'base_model': 'text+context_own',
    'visibility': VISIBILITY,
    'fold_boundaries': FOLD_BOUNDARIES,
    'grid': {k: [list(v) if isinstance(v, tuple) else v for v in vs] for k, vs in GRID.items()},
    'baseline': {k: list(v) if isinstance(v, tuple) else v for k, v in BASELINE.items()},
    'selection': [
        'highest mean fold AP',
        'ties within one standard error: smallest n-gram range, larger min_df, smaller C, balanced first',
    ],
    'success_criteria_adopt_if_all': CRITERIA,
    'label_rule': 'training rows must be opened AND dispositioned before the scoring period starts',
    'text_fixed': {'sublinear_tf': TEXT_PARAMS['sublinear_tf']},
    'logistic_regression_fixed': {'max_iter': LOGREG_PARAMS['max_iter'], 'random_state': RANDOM_SEED},
}


def settings(cfg: dict) -> tuple[dict, dict]:
    text = TEXT_PARAMS | {'ngram_range': tuple(cfg['ngram_range']), 'min_df': cfg['min_df']}
    return text, LOGREG_PARAMS | {'C': cfg['C'], 'class_weight': cfg['class_weight']}


def simplicity(cfg: dict) -> tuple:
    return (cfg['ngram_range'][1], -cfg['min_df'], cfg['C'], 0 if cfg['class_weight'] == 'balanced' else 1)


def edges(cfg: dict) -> list[str]:
    """Parameters whose chosen value is the first or last grid value (the optimum may lie outside the grid)."""
    return [k for k, vs in GRID.items() if len(vs) > 2 and cfg[k] in (vs[0], vs[-1])]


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

    def score(train, scored, cfg):
        text_params, logreg_params = settings(cfg)
        return fit_and_score(
            [r['transcript'] for r in train], [ctx[r['decision_event_id']] for r in train], [r['label'] for r in train],
            [r['transcript'] for r in scored], [ctx[r['decision_event_id']] for r in scored],
            use_text=True, use_context=True, text_params=text_params, logreg_params=logreg_params,
        )[1]  # fmt: skip

    # Stage 1: selection on rolling-origin folds. Nothing from 1-5 Dec is used here.
    folds = rolling_origin_folds(rows, FOLD_BOUNDARIES)  # the last fold ends at VALIDATION_START, so B is never scored here
    for i, (tr, sc) in enumerate(folds, 1):
        print(
            f'fold {i}: train {len(tr)} ({sum(r["label"] for r in tr)} important), score {len(sc)} ({sum(r["label"] for r in sc)} important)'
        )
    fold_labels = [[r['label'] for r in sc] for _, sc in folds]
    grid = []
    for n, values in enumerate(itertools.product(*GRID.values()), 1):
        cfg = dict(zip(GRID, values, strict=True))
        aps = [float(average_precision_score(y, score(tr, sc, cfg))) for (tr, sc), y in zip(folds, fold_labels, strict=True)]
        grid.append(
            {
                **cfg,
                'ngram_range': list(cfg['ngram_range']),
                'fold_ap': [round(a, 4) for a in aps],
                'mean_ap': round(float(np.mean(aps)), 4),
            }
        )
        print(f'[{n}/{np.prod([len(v) for v in GRID.values()])}] {cfg} mean AP {np.mean(aps):.4f}', flush=True)
    best = max(grid, key=lambda g: g['mean_ap'])
    se = statistics.stdev(best['fold_ap']) / len(best['fold_ap']) ** 0.5
    tied = [g for g in grid if g['mean_ap'] >= best['mean_ap'] - se]
    winner = min(tied, key=simplicity)
    winner_cfg = {k: (tuple(winner[k]) if k == 'ngram_range' else winner[k]) for k in GRID}
    effects = {k: {str(v): round(float(np.mean([g['mean_ap'] for g in grid if _same(g[k], v)])), 4) for v in vs} for k, vs in GRID.items()}
    print(f'best {best["mean_ap"]} (se {se:.4f}); {len(tied)} tied; winner {winner_cfg}; edges {edges(winner_cfg)}')

    # Stage 2: the single confirmation on B. The winner is already fixed above.
    train_all, valid = chronological_split(rows)
    train_b = labelled_before(train_all, VALIDATION_START)
    y_b, handling_b = [r['label'] for r in valid], [r['handling_ms'] for r in valid]
    models = {
        'defaults': (BASELINE, train_b),
        'defaults, no label rule': (BASELINE, train_all),  # reproduces 006's text+context_own on B
        'tuned': (winner_cfg, train_b),
    }
    b_scores = {m: score(tr, valid, cfg) for m, (cfg, tr) in models.items()}
    results, predictions = [], {}
    for m, s in b_scores.items():
        results.append(full_result(y_b, s, handling_b, model_id=m, feature_set='text+context_own', slice='B', split='eval'))
        predictions[f'{m}|B|eval'] = {'lead_id': [r['lead_id'] for r in valid], 'label': y_b, 'score': s}
    fold_gain = []
    for i, ((tr, sc), y) in enumerate(zip(folds, fold_labels, strict=True), 1):
        s_def, s_tun = score(tr, sc, BASELINE), score(tr, sc, winner_cfg)
        handling = [r['handling_ms'] for r in sc]
        for m, s in (('defaults', s_def), ('tuned', s_tun)):
            results.append(full_result(y, s, handling, model_id=m, feature_set='text+context_own', slice=f'fold{i}', split='eval'))
        fold_gain.append(float(average_precision_score(y, s_tun) - average_precision_score(y, s_def)))
    comparisons = [
        {'slice': 'B', 'base': 'defaults', 'other': 'tuned', **bootstrap_ap_difference(y_b, b_scores['defaults'], b_scores['tuned'], seed=RANDOM_SEED)},
        {'slice': 'B', 'base': 'defaults, no label rule', 'other': 'defaults', **bootstrap_ap_difference(y_b, b_scores['defaults, no label rule'], b_scores['defaults'], seed=RANDOM_SEED)},
    ]  # fmt: skip

    op = {
        m: next(o for o in r['operating_points'] if o['recall_target'] == 0.95)
        for r in results
        if r['slice'] == 'B'
        for m in [r['model_id']]
    }
    verdict = {
        'b_ap_gain': comparisons[0]['ap_diff'],
        'b_ci95': comparisons[0]['ci95'],
        'c1_lower_bound_above_0': comparisons[0]['ci95'][0] > 0,
        'fold_ap_gains': [round(g, 4) for g in fold_gain],
        'c2_positive_in_2_of_3_folds': sum(g > 0 for g in fold_gain) >= 2,
        'junk_cleared_95_defaults': round(junk_cleared(op['defaults']), 4),
        'junk_cleared_95_tuned': round(junk_cleared(op['tuned']), 4),
        'c3_junk_cleared_not_lower': junk_cleared(op['tuned']) >= junk_cleared(op['defaults']),
        'winner_grid_edges': edges(winner_cfg),
        'c4_not_on_grid_edge': not edges(winner_cfg),
    }
    verdict['adopt'] = all(v for k, v in verdict.items() if k.startswith('c'))
    metrics = {
        'winner': {k: list(v) if isinstance(v, tuple) else v for k, v in winner_cfg.items()},
        'best_mean_fold_ap': best['mean_ap'],
        'standard_error': round(se, 4),
        'tied_configurations': len(tied),
        'parameter_effects_mean_fold_ap': effects,
        'grid': grid,
        'verdict': verdict,
    }
    path = write_run(
        '007_text_tuning',
        snapshot,
        digest,
        PARAMS,
        metrics,
        kind='tuning',
        results=results,
        comparisons=comparisons,
        predictions=predictions,
    )
    print(f'run record: {path.name}')
    print(json.dumps(verdict, indent=2))
    for r in results:
        if r['slice'] == 'B':
            o = {x['recall_target']: x for x in r['operating_points']}
            print(
                f'B {r["model_id"]:26} AP {r["average_precision"]:.4f} {r["average_precision_ci95"]} missed@95 {o[0.95]["missed"]}/{r["positives"]}'
            )
    old = sorted(glob.glob(str(RUNS_DIR / '*006_novelty_features.json')))
    if old:
        prev = next(
            x for x in json.load(open(old[0], encoding='utf-8'))['results'] if x['model_id'] == 'text+context_own' and x['slice'] == 'B'
        )
        print(
            f'reproduction: 006 text+context_own B AP {prev["average_precision"]} vs defaults without label rule {results[1]["average_precision"]}'
        )


def _same(a, b) -> bool:
    return list(a) == list(b) if isinstance(a, list | tuple) else a == b


if __name__ == '__main__':
    sys.exit(main())
