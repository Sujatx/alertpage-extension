"""Metrics for "needs attention" scores (label 1 = Send Supervisor), led by the safety number.

Operating points describe the ranking: "if we cleared every lead scored below the threshold that
keeps recall at r, how many Send Supervisor leads would we miss and how much work would go".
A threshold chosen on the same data it is scored on is optimistic; a deployable one comes from
validation and is confirmed on later data.
"""

from collections.abc import Sequence

import numpy as np
from scipy.stats import beta
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score, roc_curve

from leadml.config import MS_PER_HOUR, RANDOM_SEED

RECALL_TARGETS = (1.0, 0.99, 0.95)
BOOTSTRAP_RESAMPLES = 1000
CURVE_POINTS = 200  # curves in run records are thinned to about this many points
CALIBRATION_BINS = 10  # quantile bins: equal lead counts, since equal-width bins at 4% positives would be near empty


def miss_rate_upper_bound(missed: int, positives: int, confidence: float = 0.95) -> float:
    """One-sided Clopper-Pearson upper bound on the true miss rate (about 3/n when nothing is missed)."""
    return 1.0 if positives == 0 else float(beta.ppf(confidence, missed + 1, positives - missed))


def cleared_at_recall(labels: Sequence[int], scores: Sequence[float], handling_ms: Sequence[int], recall: float) -> dict:
    """Clear every lead scored strictly below the threshold that keeps at least `recall` of positives.

    Ties at the threshold are kept for a human, so the miss count is never understated.
    """
    positive_scores = sorted(s for s, y in zip(scores, labels, strict=True) if y)
    allowed = int((1 - recall) * len(positive_scores) + 1e-9)
    threshold = positive_scores[allowed] if positive_scores else float('inf')
    cleared = [s < threshold for s in scores]
    missed = sum(c and y for c, y in zip(cleared, labels, strict=True))
    noise_ms = sum(h for h, y in zip(handling_ms, labels, strict=True) if not y)
    cleared_ms = sum(h for h, c, y in zip(handling_ms, cleared, labels, strict=True) if c and not y)
    tp = sum(not c and y for c, y in zip(cleared, labels, strict=True))
    fp = sum(not c and not y for c, y in zip(cleared, labels, strict=True))
    return {
        'recall_target': recall,
        'threshold': round(float(threshold), 6) if positive_scores else None,
        'confusion': {'tp': tp, 'fn': missed, 'fp': fp, 'tn': len(scores) - tp - fp - missed},  # positive = kept for a human
        'missed': missed,
        'miss_rate_upper_95': round(miss_rate_upper_bound(missed, len(positive_scores)), 4),
        'leads_cleared_share': round(sum(cleared) / len(scores), 4),
        'noise_hours_cleared': round(cleared_ms / MS_PER_HOUR, 2),
        'noise_hours_cleared_share': round(cleared_ms / noise_ms, 4) if noise_ms else 0.0,
    }


def evaluate(labels: Sequence[int], scores: Sequence[float], handling_ms: Sequence[int]) -> dict:
    """Ranking quality plus the operating points in RECALL_TARGETS."""
    constant = len(set(scores)) == 1
    return {
        'n': len(labels),
        'positives': int(sum(labels)),
        'average_precision': round(float(average_precision_score(labels, scores)), 4),  # chance = positive share
        'roc_auc': 0.5 if constant else round(float(roc_auc_score(labels, scores)), 4),
        'operating_points': [cleared_at_recall(labels, scores, handling_ms, r) for r in RECALL_TARGETS],
    }


def bootstrap_ap_difference(labels: Sequence[int], base: Sequence[float], other: Sequence[float], *, n: int = 1000, seed: int = 0) -> dict:
    """Paired bootstrap of AP(other) - AP(base): resample the same leads for both, n times.

    The 95% interval shows whether a gain is larger than what resampling the same data produces;
    an interval that includes 0 means the data cannot tell the two apart yet.
    """
    rng = np.random.default_rng(seed)
    y, a, b = np.asarray(labels), np.asarray(base), np.asarray(other)
    diffs = []
    while len(diffs) < n:
        idx = rng.integers(0, len(y), len(y))
        if y[idx].any():
            diffs.append(average_precision_score(y[idx], b[idx]) - average_precision_score(y[idx], a[idx]))
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    return {
        'ap_diff': round(float(average_precision_score(y, b) - average_precision_score(y, a)), 4),
        'ci95': [round(float(lo), 4), round(float(hi), 4)],
    }


def _thin(*axes: np.ndarray, grid_axis: int = 0) -> list[list[float]]:
    """Keep the endpoints and the point nearest each of CURVE_POINTS steps along one axis, so the shape survives."""
    x = axes[grid_axis]
    if len(x) <= CURVE_POINTS:
        keep = np.arange(len(x))
    else:
        grid = np.linspace(x.min(), x.max(), CURVE_POINTS)
        keep = np.unique(np.r_[0, len(x) - 1, [np.abs(x - g).argmin() for g in grid]])
    return [np.round(a[keep], 4).tolist() for a in axes]


def wilson_interval(positives: int, n: int, z: float = 1.96) -> list[float]:
    """95% Wilson interval for an observed rate; sensible even at 0 or n positives."""
    if n == 0:
        return [0.0, 1.0]
    p = positives / n
    centre, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(float(max(0.0, centre - half)), 4), round(float(min(1.0, centre + half)), 4)]


def calibration_bins(labels: Sequence[int], scores: Sequence[float], bins: int = CALIBRATION_BINS) -> dict:
    """Mean score vs observed Send Supervisor rate in quantile bins of the score, with counts and intervals."""
    y, s = np.asarray(labels), np.asarray(scores, dtype=float)
    edges = np.unique(np.quantile(s, np.linspace(0, 1, bins + 1)))
    which = np.searchsorted(edges[1:-1], s, side='right')
    out = {'predicted': [], 'observed': [], 'observed_ci95': [], 'n': [], 'positives': []}
    for b in np.unique(which):
        m = which == b
        pos, n = int(y[m].sum()), int(m.sum())
        out['predicted'].append(round(float(s[m].mean()), 4))
        out['observed'].append(round(pos / n, 4))
        out['observed_ci95'].append(wilson_interval(pos, n))
        out['n'].append(n)
        out['positives'].append(pos)
    return out


def workload_curve(labels: Sequence[int], scores: Sequence[float], handling_ms: Sequence[int]) -> dict:
    """For every number of tolerated misses k: clear leads scored below the (k+1)-th lowest Send Supervisor score."""
    y, s, h = np.asarray(labels), np.asarray(scores, dtype=float), np.asarray(handling_ms, dtype=float)
    thresholds = np.r_[np.sort(s[y == 1]), np.inf]
    cleared = s[None, :] < thresholds[:, None]
    noise_ms = h[y == 0].sum()
    missed = (cleared & (y == 1)).sum(axis=1).astype(float)
    leads = cleared.mean(axis=1)
    hours = (cleared & (y == 0)) @ h / noise_ms if noise_ms else np.zeros(len(thresholds))
    missed, leads, hours = _thin(missed, leads, hours)
    return {'missed': [int(m) for m in missed], 'leads_cleared_share': leads, 'noise_hours_cleared_share': hours}


def bootstrap_intervals(labels: Sequence[int], scores: Sequence[float], *, n: int = BOOTSTRAP_RESAMPLES, seed: int = RANDOM_SEED) -> dict:
    """95% percentile intervals of AP and ROC-AUC from resampling the scored leads (both classes kept present)."""
    rng = np.random.default_rng(seed)
    y, s = np.asarray(labels), np.asarray(scores, dtype=float)
    if len(set(s.tolist())) == 1:
        ap = float(y.mean())
        return {'average_precision_ci95': [round(ap, 4)] * 2, 'roc_auc_ci95': [0.5, 0.5]}
    aps, aucs = [], []
    while len(aps) < n:
        idx = rng.integers(0, len(y), len(y))
        if 0 < y[idx].sum() < len(idx):
            aps.append(average_precision_score(y[idx], s[idx]))
            aucs.append(roc_auc_score(y[idx], s[idx]))
    return {
        'average_precision_ci95': np.round(np.percentile(aps, [2.5, 97.5]), 4).tolist(),
        'roc_auc_ci95': np.round(np.percentile(aucs, [2.5, 97.5]), 4).tolist(),
    }


def full_result(labels: Sequence[int], scores: Sequence[float], handling_ms: Sequence[int], **identity: object) -> dict:
    """Everything the report plots for one (model, slice, split): metrics, intervals, curves. Aggregates only.

    `identity` names the result: model_id, feature_set, slice ('A'/'B'), split ('train'/'eval') and any
    experiment-specific coordinates (e.g. train_days, removed_group).
    """
    y, s = np.asarray(labels), np.asarray(scores, dtype=float)
    precision, recall, _ = precision_recall_curve(y, s)
    fpr, tpr, _ = roc_curve(y, s)
    recall_t, precision_t = _thin(recall, precision)
    fpr_t, tpr_t = _thin(fpr, tpr)
    return {
        **identity,
        **evaluate(labels, scores, handling_ms),
        **bootstrap_intervals(labels, scores),
        'curves': {
            'pr': {'recall': recall_t, 'precision': precision_t},
            'roc': {'fpr': fpr_t, 'tpr': tpr_t},
            'calibration': calibration_bins(labels, scores),
            'workload': workload_curve(labels, scores, handling_ms),
        },
    }
