"""Rolling-origin folds: training must precede scoring and use only labels already known."""

from datetime import UTC, datetime

from leadml.models import fit_and_score
from leadml.split import labelled_before, rolling_origin_folds

DAY = 86_400_000


def ms(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() * 1000)


def row(opened: str, hours_to_label: float, label: int = 0):
    t = ms(opened)
    return {'predicted_at': t, 'submitted_at': t + int(hours_to_label * 3_600_000), 'label': label}


def test_folds_train_strictly_before_scored_and_skip_unlabelled():
    rows = [
        row('2026-11-18', 1),
        row('2026-11-23', 30),
        row('2026-11-24', 1),
        row('2026-11-25', 1),
        row('2026-11-26', 1),
        row('2026-11-27', 1),
    ]
    folds = rolling_origin_folds(rows, ['2026-11-24', '2026-11-26', '2026-11-28'])
    assert len(folds) == 2
    for train, scored in folds:
        assert train and scored
        assert max(r['predicted_at'] for r in train) < min(r['predicted_at'] for r in scored)
        assert max(r['submitted_at'] for r in train) < min(r['predicted_at'] for r in scored)
    assert [r['predicted_at'] for r in folds[0][0]] == [ms('2026-11-18')]  # 23 Nov lead was labelled on the 24th: left out
    assert [r['predicted_at'] for r in folds[0][1]] == [ms('2026-11-24'), ms('2026-11-25')]
    assert [r['predicted_at'] for r in folds[1][1]] == [ms('2026-11-26'), ms('2026-11-27')]


def test_labelled_before_drops_pending_dispositions():
    rows = [row('2026-11-30', 1), row('2026-11-30', 40), {'predicted_at': ms('2026-11-29'), 'submitted_at': None, 'label': 0}]
    assert len(labelled_before(rows, '2026-12-01')) == 1


def test_default_model_params_equal_explicit_defaults():
    from leadml.models import LOGREG_PARAMS, TEXT_PARAMS

    text = ['engine one fire', 'false alarm test', 'structure fire flames', 'alarm test', 'house fire smoke', 'routine check'] * 3
    ctx = [{'n': float(i % 4)} for i in range(len(text))]
    y = [1, 0, 1, 0, 1, 0] * 3
    kw = {'use_text': True, 'use_context': True, 'context_columns': ('n',)}
    base = fit_and_score(text, ctx, y, text, ctx, **kw)
    explicit = fit_and_score(text, ctx, y, text, ctx, text_params=TEXT_PARAMS, logreg_params=LOGREG_PARAMS, **kw)
    assert base == explicit
    tuned = fit_and_score(
        text, ctx, y, text, ctx, text_params=TEXT_PARAMS | {'ngram_range': (1, 1)}, logreg_params=LOGREG_PARAMS | {'C': 0.1}, **kw
    )
    assert tuned != base


def test_classifier_override_returns_decision_values_and_char_ngrams_work():
    from sklearn.svm import LinearSVC

    text = ['engine one fire', 'false alarm test', 'structure fire flames', 'alarm test', 'house fire smoke', 'routine check'] * 3
    ctx = [{'n': float(i % 4)} for i in range(len(text))]
    y = [1, 0, 1, 0, 1, 0] * 3
    kw = {
        'use_text': True,
        'use_context': True,
        'context_columns': ('n',),
        'text_params': {'analyzer': 'char_wb', 'ngram_range': (2, 4), 'min_df': 2},
    }
    _, scored = fit_and_score(text, ctx, y, text, ctx, classifier=LinearSVC(C=1.0, random_state=0), **kw)
    assert min(scored) < 0  # decision values, not probabilities
    assert all(s > 0 for s, label in zip(scored, y, strict=True) if label) and all(
        s < 0 for s, label in zip(scored, y, strict=True) if not label
    )
