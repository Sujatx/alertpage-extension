"""Experiment 001: is there any signal in the lead text alone?

Always-noise baseline vs TF-IDF word/bigram features + logistic regression on the transcript shown
when the lead was opened. Chronological split from leadml.config (slice B). Fixed parameters, no tuning.
Schema-2 re-run of 2026-12-05T170014 (same recipe, same numbers, plus curves and intervals).

    uv run python experiments/001_text_baseline.py
"""

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import RANDOM_SEED, VALIDATION_START
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.evaluate import full_result
from leadml.split import chronological_split
from leadml.tracking import write_run

PARAMS = {
    'validation_start': VALIDATION_START,
    'text': 'transcript',
    'tfidf': {'ngram_range': [1, 2], 'min_df': 2, 'sublinear_tf': True},
    'logistic_regression': {'C': 1.0, 'class_weight': 'balanced', 'max_iter': 2000, 'random_state': RANDOM_SEED},
    'reference_model': 'text',
}
SUPERSEDES = '2026-12-05T170014-001_text_baseline.json'


def main() -> None:
    snapshot = latest_snapshot()
    con, digest, results = build(snapshot)
    if failed := failed_checks(results):
        raise SystemExit(f'dataset rejected: {failed}')
    try:
        train, valid = chronological_split(load_examples(con))
    finally:
        con.close()

    def columns(rows):
        return [r['transcript'] for r in rows], [r['label'] for r in rows], [r['handling_ms'] for r in rows]

    x_train, y_train, h_train = columns(train)
    x_valid, y_valid, h_valid = columns(valid)

    tfidf, lr = PARAMS['tfidf'], PARAMS['logistic_regression']
    model = make_pipeline(
        TfidfVectorizer(ngram_range=tuple(tfidf['ngram_range']), min_df=tfidf['min_df'], sublinear_tf=tfidf['sublinear_tf']),
        LogisticRegression(**lr),
    )
    model.fit(x_train, y_train)

    scores = {
        ('always_noise', 'eval'): [0.0] * len(y_valid),
        ('text', 'train'): model.predict_proba(x_train)[:, 1].tolist(),  # in-sample: shows overfitting, not quality
        ('text', 'eval'): model.predict_proba(x_valid)[:, 1].tolist(),
    }
    data = {'train': (train, y_train, h_train), 'eval': (valid, y_valid, h_valid)}
    results = [
        full_result(data[split][1], s, data[split][2], model_id=model_id, feature_set=None, slice='B', split=split)
        for (model_id, split), s in scores.items()
    ]
    predictions = {
        f'{model_id}|B|{split}': {'lead_id': [r['lead_id'] for r in data[split][0]], 'label': data[split][1], 'score': s}
        for (model_id, split), s in scores.items()
    }
    path = write_run(
        '001_text_baseline',
        snapshot,
        digest,
        PARAMS,
        {},
        kind='evaluation',
        results=results,
        predictions=predictions,
        supersedes=SUPERSEDES,
    )
    print(f'run record: {path.name}  (train {len(train)} / validation {len(valid)} examples)')
    for m in results:
        ap, roc = m['average_precision'], m['roc_auc']
        print(f'\n{m["model_id"]} [{m["split"]}] n={m["n"]} positives={m["positives"]} AP={ap} {m["average_precision_ci95"]} ROC-AUC={roc}')
        for op in m['operating_points']:
            print(
                f'  recall>={op["recall_target"]:.2f}: missed {op["missed"]} (95% bound {op["miss_rate_upper_95"]:.1%}), '
                f'leads cleared {op["leads_cleared_share"]:.1%}, noise hours cleared {op["noise_hours_cleared"]} '
                f'({op["noise_hours_cleared_share"]:.1%})'
            )


if __name__ == '__main__':
    main()
