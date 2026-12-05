"""Experiment 005: ablation. What does each input group contribute to the full model (text+context_all)?

Remove one group at a time, refit with the same fixed recipe, and compare scored AP with the full model
by paired bootstrap (same leads resampled for both). Groups:
  text                  the TF-IDF lead text
  lead_fields           is_water_damage, is_general_fire_only, is_cad_feed, radio_age_min
  source_novelty        source_leads_60m, source_min_since_last
  county_cat_novelty    county_cat_leads_60m, county_cat_min_since_last
Slices as in 003 (A trains 18-24 Nov and scores 25-30 Nov; B trains 18-30 Nov and scores validation).

    uv run python experiments/005_ablation.py
"""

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
FULL = 'text+context_all'
GROUPS = {
    'text': (),
    'lead_fields': ('is_water_damage', 'is_general_fire_only', 'is_cad_feed', 'radio_age_min'),
    'source_novelty': ('source_leads_60m', 'source_min_since_last'),
    'county_cat_novelty': ('county_cat_leads_60m', 'county_cat_min_since_last'),
}
PARAMS = {
    'full_model': FULL,
    'groups': {k: list(v) for k, v in GROUPS.items()},
    'text': {k: list(v) if isinstance(v, tuple) else v for k, v in TEXT_PARAMS.items()},
    'logistic_regression': LOGREG_PARAMS,
    'slices': {'A': f'train before {SLICE_A_START}, score until validation', 'B': 'train before validation, score validation'},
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
    ctx = {r['decision_event_id']: f for r, f in zip(rows, build_features(rows, views, leads, 'all'), strict=True)}

    train_all, valid = chronological_split(rows)
    a_train, a_scored = chronological_split(train_all, SLICE_A_START)
    slices = {'A': (a_train, a_scored), 'B': (train_all, valid)}
    variants = {None: (True, tuple(FEATURES))} | {
        group: (group != 'text', tuple(f for f in FEATURES if f not in columns)) for group, columns in GROUPS.items()
    }

    results, comparisons, predictions = [], [], {}
    for slice_name, (train, scored) in slices.items():
        labels = [r['label'] for r in scored]
        scores = {}
        for removed, (use_text, columns) in variants.items():
            _, scores[removed] = fit_and_score(
                [r['transcript'] for r in train],
                [ctx[r['decision_event_id']] for r in train],
                [r['label'] for r in train],
                [r['transcript'] for r in scored],
                [ctx[r['decision_event_id']] for r in scored],
                use_text=use_text,
                use_context=True,
                context_columns=columns,
            )
            model_id = FULL if removed is None else f'{FULL} - {removed}'
            results.append(
                full_result(
                    labels,
                    scores[removed],
                    [r['handling_ms'] for r in scored],
                    model_id=model_id,
                    feature_set='v1-all',
                    slice=slice_name,
                    split='eval',
                    removed_group=removed,
                )
            )
            predictions[f'{model_id}|{slice_name}|eval'] = {
                'lead_id': [r['lead_id'] for r in scored],
                'label': labels,
                'score': scores[removed],
            }
        comparisons += [
            {
                'slice': slice_name,
                'base': FULL,
                'other': f'{FULL} - {g}',
                **bootstrap_ap_difference(labels, scores[None], scores[g], seed=RANDOM_SEED),
            }
            for g in GROUPS
        ]

    path = write_run(
        '005_ablation', snapshot, digest, PARAMS, {}, kind='ablation', results=results, comparisons=comparisons, predictions=predictions
    )
    print(f'run record: {path.name}')
    for m in results:
        print(f'{m["slice"]} {m["model_id"]:40} AP {m["average_precision"]:.3f} {m["average_precision_ci95"]}')
    for c in comparisons:
        print(f'{c["slice"]}: AP change when removing {c["other"].split(" - ")[1]:20} {c["ap_diff"]:+.3f}, 95% interval {c["ci95"]}')


if __name__ == '__main__':
    main()
