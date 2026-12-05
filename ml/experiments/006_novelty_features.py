"""Experiment 006: do incident-novelty features (v2) improve on Argus 0.1?

Argus 0.1 recipe = text + the 8 v1 context features, all-dispatcher visibility (text+context_all). Every
variant keeps the dataset, slices, TF-IDF and logistic regression settings of Argus 0.1 and only adds
columns (leadml.features.NOVELTY_GROUPS):
  1. each v2 group alone on top of Argus 0.1 (visibility all, as Argus 0.1);
  2. combined: the groups whose AP gain is above 0 in both slices (rule fixed before the run), and all groups;
  3. visibility: v1 and v1 + all groups, both built from own-dispatcher history and from what the server had
     received (other dispatcher's openings late by upload delay), each against its own v1 base.
AP gains are paired bootstrap differences on the same scored leads. Slices as in 003 (A trains 18-24 Nov and
scores 25-30 Nov; B trains 18-30 Nov and scores validation). The held-out test window is never loaded.

    uv run python experiments/006_novelty_features.py
"""

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import CLOCK_MARGIN_MS, RANDOM_SEED, SLICE_A_START
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.evaluate import bootstrap_ap_difference, full_result
from leadml.features import (
    FEATURES,
    NOVELTY_FEATURES,
    NOVELTY_GROUPS,
    NOVELTY_WINDOW_MS,
    build_features,
    build_novelty_features,
    load_context,
)
from leadml.models import LOGREG_PARAMS, TEXT_PARAMS, fit_and_score
from leadml.registry import load_registry
from leadml.split import chronological_split
from leadml.tracking import write_run

BENCHMARK = 'bench-2026-12-05'
BASE = 'text+context_all'  # the Argus 0.1 recipe
V1 = tuple(FEATURES)
ALL_V2 = V1 + tuple(NOVELTY_FEATURES)
PARAMS = {
    'base_model': BASE,
    'benchmark': BENCHMARK,
    'groups': {k: list(v) for k, v in NOVELTY_GROUPS.items()},
    'combine_rule': 'groups whose AP gain over the base is above 0 in both slices',
    'novelty_window_ms': NOVELTY_WINDOW_MS,
    'clock_margin_ms': CLOCK_MARGIN_MS,
    'text': {k: list(v) if isinstance(v, tuple) else v for k, v in TEXT_PARAMS.items()},
    'logistic_regression': LOGREG_PARAMS,
    'slices': {'A': f'train before {SLICE_A_START}, score until validation', 'B': 'train before validation, score validation'},
}


def main() -> None:
    snapshot = latest_snapshot()
    con, digest, checks = build(snapshot)
    if failed := failed_checks(checks):
        raise SystemExit(f'dataset rejected: {failed}')
    if digest != load_registry()['benchmarks'][BENCHMARK]['examples_digest']:
        raise SystemExit(f'examples digest {digest} is not benchmark {BENCHMARK}: results would not compare with Argus 0.1')
    try:
        rows = load_examples(con)
        views, leads = load_context(con)
    finally:
        con.close()

    ctx = {}  # visibility -> decision_event_id -> v1 + v2 features
    for vis in ('all', 'own', 'received'):
        merged = [
            a | b for a, b in zip(build_features(rows, views, leads, vis), build_novelty_features(rows, views, leads, vis), strict=True)
        ]
        ctx[vis] = {r['decision_event_id']: f for r, f in zip(rows, merged, strict=True)}

    train_all, valid = chronological_split(rows)
    a_train, a_scored = chronological_split(train_all, SLICE_A_START)
    slices = {'A': (a_train, a_scored), 'B': (train_all, valid)}

    def score(train, scored, vis, columns):
        return fit_and_score(
            [r['transcript'] for r in train],
            [ctx[vis][r['decision_event_id']] for r in train],
            [r['label'] for r in train],
            [r['transcript'] for r in scored],
            [ctx[vis][r['decision_event_id']] for r in scored],
            use_text=True,
            use_context=True,
            context_columns=columns,
        )[1]

    # Step 1: each group alone on top of Argus 0.1.
    variants = {BASE: ('all', V1, 'base', None)} | {f'{BASE} + {g}': ('all', V1 + cols, 'group', g) for g, cols in NOVELTY_GROUPS.items()}
    scores = {s: {m: score(*slices[s], vis, cols) for m, (vis, cols, _, _) in variants.items()} for s in slices}
    labels = {s: [r['label'] for r in slices[s][1]] for s in slices}
    gains = {
        (s, g): bootstrap_ap_difference(labels[s], scores[s][BASE], scores[s][f'{BASE} + {g}'], seed=RANDOM_SEED)
        for s in slices
        for g in NOVELTY_GROUPS
    }

    # Step 2: combine; step 3: visibility.
    useful = [g for g in NOVELTY_GROUPS if all(gains[s, g]['ap_diff'] > 0 for s in slices)]
    later = {f'{BASE} + all novelty': ('all', ALL_V2, 'combined', 'all')}
    if useful and len(useful) < len(NOVELTY_GROUPS):
        later[f'{BASE} + useful novelty'] = ('all', V1 + tuple(f for g in useful for f in NOVELTY_GROUPS[g]), 'combined', '+'.join(useful))
    for vis in ('own', 'received'):
        later[f'text+context_{vis}'] = (vis, V1, 'visibility_base', vis)
        later[f'text+context_{vis} + all novelty'] = (vis, ALL_V2, 'visibility', vis)
    for s in slices:
        scores[s] |= {m: score(*slices[s], vis, cols) for m, (vis, cols, _, _) in later.items()}
    variants |= later

    results, comparisons, predictions = [], [], {}
    for s, (_, scored) in slices.items():
        handling = [r['handling_ms'] for r in scored]
        for m, (vis, cols, step, group) in variants.items():
            results.append(
                full_result(
                    labels[s], scores[s][m], handling, model_id=m, feature_set=f'v1+{len(cols) - len(V1)}-{vis}', slice=s, split='eval',
                    variant=step, group=group, visibility=vis, n_features=len(cols),
                )
            )  # fmt: skip
            predictions[f'{m}|{s}|eval'] = {'lead_id': [r['lead_id'] for r in scored], 'label': labels[s], 'score': scores[s][m]}
        pairs = [(BASE, m) for m in variants if m != BASE] + [
            (f'text+context_{v}', f'text+context_{v} + all novelty') for v in ('own', 'received')
        ]
        for b, o in pairs:  # same seed as step 1, so group gains repeat exactly
            comparisons.append(
                {'slice': s, 'base': b, 'other': o, **bootstrap_ap_difference(labels[s], scores[s][b], scores[s][o], seed=RANDOM_SEED)}
            )

    params = PARAMS | {'useful_groups': useful}
    path = write_run(
        '006_novelty_features', snapshot, digest, params, {}, kind='feature_groups', results=results, comparisons=comparisons,
        predictions=predictions,
    )  # fmt: skip
    print(f'run record: {path.name}  useful groups: {useful}')
    for m in results:
        op = {o['recall_target']: o for o in m['operating_points']}
        print(
            f'{m["slice"]} {m["model_id"]:42} AP {m["average_precision"]:.3f} {m["average_precision_ci95"]} ROC {m["roc_auc"]:.3f} '
            f'cleared@100/99/95 {op[1.0]["leads_cleared_share"]:.1%}/{op[0.99]["leads_cleared_share"]:.1%}/{op[0.95]["leads_cleared_share"]:.1%}'
        )
    for c in comparisons:
        print(f'{c["slice"]}: {c["other"]:42} vs {c["base"]:24} {c["ap_diff"]:+.3f} {c["ci95"]}')


if __name__ == '__main__':
    main()
