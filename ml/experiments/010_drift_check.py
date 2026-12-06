"""Experiment 010: does the data drift enough that a stale model gets worse, and does a sliding window help?

Same recipe as 007-009 (Text + context (own), defaults). Four scoring blocks, each scored by three training strategies,
every one trained only on leads opened AND dispositioned before the block starts:
  * expanding: everything before the block (what the other experiments do);
  * frozen: trained once on the days before the first block, never refreshed (a stale model);
  * sliding: only the 7 days before the block.
Rules fixed before the run (descriptive analysis; nothing is adopted or registered from it):
  * Staleness matters if frozen trails expanding with a paired AP interval entirely below 0 in at least 2 blocks.
  * A sliding window is worth a follow-up if it beats expanding with an interval entirely above 0 in at least 2 blocks.
Drift descriptors per block: share of important leads, share of words never seen by the frozen model, and the share
of leads a fixed score cutoff of 0.10 would label under the frozen model. 1-5 Dec is one of the blocks (it is a
comparison set; no model is chosen from this run). Held-out test window: never loaded (asserted).

    uv run python experiments/010_drift_check.py
"""

import sys
from datetime import UTC, date, datetime

import numpy as np
from sklearn.feature_extraction.text import CountVectorizer

from leadml.build import build
from leadml.checks import failed_checks
from leadml.config import MS_PER_DAY, MS_PER_SECOND, RANDOM_SEED, TEST_START, TEST_START_MS
from leadml.data import latest_snapshot
from leadml.dataset import load_examples
from leadml.evaluate import bootstrap_ap_difference, full_result
from leadml.features import build_features, load_context
from leadml.models import fit_and_score
from leadml.registry import load_registry
from leadml.split import rolling_origin_folds
from leadml.tracking import write_run

BENCHMARK = 'bench-2026-12-05'
VISIBILITY = 'own'
BOUNDARIES = ['2026-11-24', '2026-11-26', '2026-11-28', '2026-12-01', TEST_START]  # block i scores [b_i, b_i+1)
BLOCK_NAMES = ['24-25 Nov', '26-27 Nov', '28-30 Nov', '1-5 Dec']
SLIDING_DAYS = 7
FIXED_CUTOFF = 0.10  # illustrative score cutoff, only to watch the labelled share move
STRATEGIES = ('expanding', 'frozen', 'sliding')
RULES = [
    'staleness matters: frozen trails expanding, interval below 0, in at least 2 blocks',
    'sliding worth a follow-up: sliding beats expanding, interval above 0, in at least 2 blocks',
]
PARAMS = {
    'benchmark': BENCHMARK,
    'base_model': 'text+context_own, defaults (as 007-009)',
    'visibility': VISIBILITY,
    'boundaries': BOUNDARIES,
    'blocks': BLOCK_NAMES,
    'sliding_days': SLIDING_DAYS,
    'fixed_cutoff': FIXED_CUTOFF,
    'rules_fixed_before_run': RULES,
    'label_rule': 'training rows must be opened AND dispositioned before the block starts',
}


def start_ms(day: str) -> float:
    return datetime.combine(date.fromisoformat(day), datetime.min.time(), UTC).timestamp() * MS_PER_SECOND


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

    def score(train, scored):
        return fit_and_score(
            [r['transcript'] for r in train], [ctx[r['decision_event_id']] for r in train], [r['label'] for r in train],
            [r['transcript'] for r in scored], [ctx[r['decision_event_id']] for r in scored],
            use_text=True, use_context=True,
        )[1]  # fmt: skip

    blocks = rolling_origin_folds(rows, BOUNDARIES)  # (expanding training rows, scored rows) per block
    frozen_train = blocks[0][0]
    tokenizer = CountVectorizer(min_df=1)
    tokenizer.fit([r['transcript'] for r in frozen_train])
    known, analyze = set(tokenizer.vocabulary_), tokenizer.build_analyzer()

    results, comparisons, descriptors, scores = [], [], [], {}
    for i, (expanding, scored) in enumerate(blocks):
        cutoff_ms = start_ms(BOUNDARIES[i])
        train = {
            'expanding': expanding,
            'frozen': frozen_train,
            'sliding': [r for r in expanding if r['predicted_at'] >= cutoff_ms - SLIDING_DAYS * MS_PER_DAY],
        }
        y = [r['label'] for r in scored]
        handling = [r['handling_ms'] for r in scored]
        scores[i] = {s: score(train[s], scored) for s in STRATEGIES}
        for s in STRATEGIES:
            results.append(
                full_result(y, scores[i][s], handling, model_id=s, feature_set='text+context_own', slice=BLOCK_NAMES[i], split='eval', train_leads=len(train[s]))
            )  # fmt: skip
        for base, other in (('expanding', 'frozen'), ('expanding', 'sliding')):
            comparisons.append(
                {'slice': BLOCK_NAMES[i], 'base': base, 'other': other, **bootstrap_ap_difference(y, scores[i][base], scores[i][other], seed=RANDOM_SEED)}
            )  # fmt: skip
        tokens = [t for r in scored for t in analyze(r['transcript'])]
        descriptors.append(
            {
                'block': BLOCK_NAMES[i],
                'leads': len(y),
                'important': int(sum(y)),
                'important_share': round(sum(y) / len(y), 4),
                'unseen_word_share': round(sum(t not in known for t in tokens) / max(1, len(tokens)), 4),
                'frozen_labelled_share_at_fixed_cutoff': round(float(np.mean(np.array(scores[i]['frozen']) < FIXED_CUTOFF)), 4),
                'frozen_mean_score': round(float(np.mean(scores[i]['frozen'])), 4),
            }
        )

    stale = [c for c in comparisons if c['other'] == 'frozen' and c['ci95'][1] < 0]
    slide = [c for c in comparisons if c['other'] == 'sliding' and c['ci95'][0] > 0]
    verdict = {
        'blocks_where_frozen_trails': [c['slice'] for c in stale],
        'staleness_matters': len(stale) >= 2,
        'blocks_where_sliding_beats': [c['slice'] for c in slide],
        'sliding_worth_follow_up': len(slide) >= 2,
    }
    path = write_run(
        '010_drift_check', snapshot, digest, PARAMS, {'descriptors': descriptors, 'verdict': verdict}, kind='drift_check', results=results, comparisons=comparisons
    )  # fmt: skip
    print(f'run record: {path.name}')
    for d in descriptors:
        print(d)
    for r in results:
        print(
            f'{r["slice"]:10} {r["model_id"]:10} train {r["train_leads"]:5d} AP {r["average_precision"]:.4f} {r["average_precision_ci95"]}'
        )
    for c in comparisons:
        print(f'{c["slice"]:10} {c["other"]:9} vs expanding {c["ap_diff"]:+.4f} {c["ci95"]}')
    print(verdict)


if __name__ == '__main__':
    sys.exit(main())
