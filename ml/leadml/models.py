"""Model recipes shared by experiments. Fit on training rows only; transforms learn nothing from scored rows."""

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from leadml.config import RANDOM_SEED
from leadml.features import FEATURES

TEXT_PARAMS = {'ngram_range': (1, 2), 'min_df': 2, 'sublinear_tf': True}
LOGREG_PARAMS = {'C': 1.0, 'class_weight': 'balanced', 'max_iter': 5000, 'random_state': RANDOM_SEED}


def context_matrix(rows: Sequence[dict[str, float]], columns: Sequence[str] = tuple(FEATURES)) -> np.ndarray:
    """The given features (FEATURES order by default), log1p-compressed: counts and minutes have long tails, flags stay 0/1-ish."""
    return np.log1p(np.array([[r[name] for name in columns] for r in rows], dtype=float))


def fit_and_score(
    train_text: Sequence[str],
    train_context: Sequence[dict[str, float]],
    y_train: Sequence[int],
    score_text: Sequence[str],
    score_context: Sequence[dict[str, float]],
    *,
    use_text: bool,
    use_context: bool,
    context_columns: Sequence[str] = tuple(FEATURES),
    text_params: Mapping | None = None,
    logreg_params: Mapping | None = None,
    classifier: Any = None,
) -> tuple[list[float], list[float]]:
    """Logistic regression on TF-IDF text and/or scaled context features.

    Returns (scores on the training rows, scores on the scored rows) from the one fitted model; the
    training scores are in-sample and only show overfitting. `text_params` / `logreg_params` replace the
    defaults (TEXT_PARAMS, LOGREG_PARAMS) wholesale; experiments that tune pass the full dict. `classifier` is an
    unfitted scikit-learn estimator that replaces the logistic regression (`logreg_params` is then ignored); one
    without `predict_proba`, such as a linear SVM, returns its decision values: they rank leads but are not probabilities.
    """
    train_parts, score_parts = [], []
    if use_text:
        tfidf = TfidfVectorizer(**(TEXT_PARAMS if text_params is None else text_params))
        train_parts.append(tfidf.fit_transform(train_text))
        score_parts.append(tfidf.transform(score_text))
    if use_context:
        scaler = StandardScaler()
        train_parts.append(csr_matrix(scaler.fit_transform(context_matrix(train_context, context_columns))))
        score_parts.append(csr_matrix(scaler.transform(context_matrix(score_context, context_columns))))
    x_train = hstack(train_parts).tocsr()
    model = classifier or LogisticRegression(**(LOGREG_PARAMS if logreg_params is None else logreg_params))
    model.fit(x_train, y_train)

    def scores(x) -> list[float]:
        return (model.predict_proba(x)[:, 1] if hasattr(model, 'predict_proba') else model.decision_function(x)).tolist()

    return scores(x_train), scores(hstack(score_parts).tocsr())
