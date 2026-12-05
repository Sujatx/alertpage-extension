"""Metric maths and the run-record content guard: mistakes here would misreport safety."""

import pytest

from leadml.evaluate import cleared_at_recall, miss_rate_upper_bound
from leadml.tracking import _check_no_content


def test_cleared_at_full_recall_keeps_every_positive_and_ties():
    labels = [1, 0, 0, 1, 0]
    scores = [0.5, 0.1, 0.5, 0.9, 0.2]  # the noise lead tied with the lowest positive stays for a human
    handling = [10, 3_600_000, 1, 10, 3_600_000]
    op = cleared_at_recall(labels, scores, handling, 1.0)
    assert op['missed'] == 0
    assert op['leads_cleared_share'] == 0.4
    assert op['noise_hours_cleared'] == 2.0


def test_lower_recall_allows_misses():
    labels = [1, 1, 1, 1, 0]
    op = cleared_at_recall(labels, [0.1, 0.6, 0.7, 0.8, 0.2], [1] * 5, 0.75)
    assert op['missed'] == 1


def test_upper_bound_is_about_three_over_n():
    assert miss_rate_upper_bound(0, 100) == pytest.approx(0.0295, abs=0.001)


def test_run_record_refuses_text():
    _check_no_content({'metrics': {'ap': 0.3}, 'params': {'text': 'transcript'}})
    with pytest.raises(ValueError):
        _check_no_content({'params': {'example': 'x' * 500}})


def test_calibration_bins_cover_every_lead_once():
    import random

    from leadml.evaluate import calibration_bins

    rng = random.Random(0)
    labels = [int(rng.random() < 0.05) for _ in range(997)]
    cal = calibration_bins(labels, [rng.random() for _ in labels])
    assert sum(cal['n']) == 997 and sum(cal['positives']) == sum(labels)
    assert all(lo <= o <= hi for o, (lo, hi) in zip(cal['observed'], cal['observed_ci95'], strict=True))


def test_workload_curve_starts_safe_and_ends_clearing_everything():
    from leadml.evaluate import workload_curve

    w = workload_curve([1, 0, 0, 1, 0], [0.5, 0.1, 0.5, 0.9, 0.2], [1] * 5)
    assert (w['missed'][0], w['leads_cleared_share'][0]) == (0, 0.4)  # same as cleared_at_recall(..., 1.0)
    assert (w['missed'][-1], w['leads_cleared_share'][-1]) == (2, 1.0)
