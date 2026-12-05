"""Model recipes shared by experiments. Fit on training rows only; transforms learn nothing from scored rows."""

from collections.abc import Sequence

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
) -> tuple[list[float], list[float]]:
    """Logistic regression on TF-IDF text and/or scaled context features.

    Returns (scores on the training rows, scores on the scored rows) from the one fitted model; the
    training scores are in-sample and only show overfitting.
    """
    train_parts, score_parts = [], []
    if use_text:
        tfidf = TfidfVectorizer(**TEXT_PARAMS)
        train_parts.append(tfidf.fit_transform(train_text))
        score_parts.append(tfidf.transform(score_text))
    if use_context:
        scaler = StandardScaler()
        train_parts.append(csr_matrix(scaler.fit_transform(context_matrix(train_context, context_columns))))
        score_parts.append(csr_matrix(scaler.transform(context_matrix(score_context, context_columns))))
    x_train = hstack(train_parts).tocsr()
    model = LogisticRegression(**LOGREG_PARAMS).fit(x_train, y_train)
    return model.predict_proba(x_train)[:, 1].tolist(), model.predict_proba(hstack(score_parts).tocsr())[:, 1].tolist()
