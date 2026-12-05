"""Experiment 004: learning curve. Would more days of data help, or are the features the limit?

Same fixed models as 003 (text, text+context_all). Each slice keeps its scored days fixed and trains on
the first days of data up to a cutoff:
  A scores 25-30 Nov, cutoffs 20, 22, 25 Nov
  B scores the validation days (1-5 Dec), cutoffs 20, 22, 25, 28 Nov and 1 Dec
Train AP (in-sample) and scored AP are both recorded, so the gap between them shows overfitting.

    uv run python experiments/004_learning_curve.py
"""

from datetime import UTC, date, datetime

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import MS_PER_DAY, MS_PER_SECOND, VALIDATION_START
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.evaluate import full_result
from leadml.features import FEATURES, build_features, load_context
from leadml.models import LOGREG_PARAMS, TEXT_PARAMS, fit_and_score
from leadml.split import chronological_split
from leadml.tracking import write_run

SLICE_A_START = '2026-11-25'
CUTOFFS = ('2026-11-20', '2026-11-22', '2026-11-25', '2026-11-28', '2026-12-01')
MODELS = {'text': (True, False), 'text+context_all': (True, True)}  # name -> (use_text, use_context); context visibility 'all'
PARAMS = {
    'features': list(FEATURES),
    'text': {k: list(v) if isinstance(v, tuple) else v for k, v in TEXT_PARAMS.items()},
    'logistic_regression': LOGREG_PARAMS,
    'cutoffs': list(CUTOFFS),
    'slices': {'A': f'score {SLICE_A_START} until validation', 'B': 'score validation'},
}


def utc_ms(day: str) -> int:
    return int(datetime.combine(date.fromisoformat(day), datetime.min.time(), UTC).timestamp() * MS_PER_SECOND)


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
    first_day_ms = utc_ms(datetime.fromtimestamp(rows[0]['predicted_at'] / MS_PER_SECOND, UTC).date().isoformat())

    before_valid, valid = chronological_split(rows)
    _, a_scored = chronological_split(before_valid, SLICE_A_START)
    slices = {'A': (SLICE_A_START, a_scored), 'B': (VALIDATION_START, valid)}

    results, predictions = [], {}
    for slice_name, (scored_from, scored) in slices.items():
        for cutoff in (c for c in CUTOFFS if c <= scored_from):
            train, _ = chronological_split(rows, cutoff)
            train_days = round((utc_ms(cutoff) - first_day_ms) / MS_PER_DAY)
            for model_name, (use_text, use_context) in MODELS.items():
                train_scores, scores = fit_and_score(
                    [r['transcript'] for r in train],
                    [ctx[r['decision_event_id']] for r in train],
                    [r['label'] for r in train],
                    [r['transcript'] for r in scored],
                    [ctx[r['decision_event_id']] for r in scored],
                    use_text=use_text,
                    use_context=use_context,
                )
                for split, rows_, s in (('train', train, train_scores), ('eval', scored, scores)):
                    labels = [r['label'] for r in rows_]
                    results.append(
                        full_result(
                            labels,
                            s,
                            [r['handling_ms'] for r in rows_],
                            model_id=model_name,
                            feature_set='v1-all' if use_context else None,
                            slice=slice_name,
                            split=split,
                            train_until=cutoff,
                            train_days=train_days,
                            n_train=len(train),
                        )
                    )
                    predictions[f'{model_name}|{slice_name}|{split}|{cutoff}'] = {
                        'lead_id': [r['lead_id'] for r in rows_],
                        'label': labels,
                        'score': s,
                    }

    path = write_run('004_learning_curve', snapshot, digest, PARAMS, {}, kind='learning_curve', results=results, predictions=predictions)
    print(f'run record: {path.name}')
    print(f'{"slice model":22} {"days":>4} {"n_train":>7} {"train AP":>8} {"scored AP":>9}  95% CI')
    for tr, ev in zip(results[::2], results[1::2], strict=True):
        print(
            f'{ev["slice"]} {ev["model_id"]:20} {ev["train_days"]:4} {ev["n_train"]:7} {tr["average_precision"]:8.3f} '
            f'{ev["average_precision"]:9.3f}  {ev["average_precision_ci95"]}'
        )


if __name__ == '__main__':
    main()
