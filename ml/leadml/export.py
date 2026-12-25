"""Export a fitted Argus model to `model.json` so the extension can score leads without Python (ADR-0021).

The extension's scorer was removed 2026-12-25 (ADR-0024); it is in git history (6fc283a).

`score_with_spec` is the written scoring spec as Python code: the JavaScript scorer must give the same numbers.
Tests prove it equals scikit-learn; the removed JavaScript test proved the extension equalled it.

    uv run python -m leadml.export --fixture   # synthetic model + cases for tests/fixtures (committed)
    uv run python -m leadml.export             # real model from the latest snapshot -> ml/export/ (local only)
"""

import argparse
import hashlib
import json
import math
import random
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from leadml.config import RANDOM_SEED, REPO_ROOT, RUNS_DIR, TEST_START, TEST_START_MS
from leadml.features import FEATURES
from leadml.models import TEXT_PARAMS, FittedModel, fit_model

FORMAT = 1
EXPORT_DIR = REPO_ROOT / 'ml' / 'export'  # model.json and the real-lead golden file: derived from transcripts, never in git
FIXTURE = REPO_ROOT / 'tests' / 'fixtures' / 'argus-golden.json'  # synthetic only: safe to commit
CONTEXT_FIXTURE = REPO_ROOT / 'tests' / 'fixtures' / 'argus-context-golden.json'
CUTOFF_RUN = '2026-12-06T070831-009_label_threshold.json'  # run record holding the cutoff set on earlier folds
SAFETY_LEVEL = 0.99  # ADR-0020 working default
SIG = 10  # significant digits kept in the file; far below the 1e-6 parity tolerance
TOKENIZER = {
    'lowercase': True,
    'tokens': 'maximal runs of letters, digits or underscore, at least 2 characters long',
    'ngram_range': list(TEXT_PARAMS['ngram_range']),
    'term_join': ' ',
    'tf': '1 + ln(count)' if TEXT_PARAMS['sublinear_tf'] else 'count',
    'weight': 'tf * idf',
    'norm': 'l2',
}


def _round(values) -> list[float]:
    return [float(f'{v:.{SIG}g}') for v in np.asarray(values, dtype=float).ravel()]


def export_model(fitted: FittedModel, *, model_id: str, recipe: str, cutoff: Mapping, trained_on: Mapping) -> dict:
    """The file the extension loads. Needs a text + context recipe fitted by `fit_model` (logistic regression)."""
    assert fitted.tfidf is not None and fitted.scaler is not None, 'only the text + context recipe is exported'
    coef = fitted.classifier.coef_[0]
    vocabulary = fitted.tfidf.vocabulary_
    terms = sorted(vocabulary, key=vocabulary.get)
    assert [vocabulary[t] for t in terms] == list(range(len(terms)))
    n = len(terms)
    return {
        'format': FORMAT,
        'model_id': model_id,
        'recipe': recipe,
        'trained_on': dict(trained_on),
        'tokenizer': TOKENIZER,
        'terms': terms,
        'idf': _round(fitted.tfidf.idf_),
        'text_weights': _round(coef[:n]),
        'context': {
            'columns': list(fitted.context_columns),
            'transform': 'ln(1 + x), then (x - mean) / scale',
            'mean': _round(fitted.scaler.mean_),
            'scale': _round(fitted.scaler.scale_),
            'weights': _round(coef[n:]),
        },
        'intercept': _round(fitted.classifier.intercept_)[0],
        'score': '1 / (1 + exp(-z)), z = intercept + text part + context part',
        'cutoff': dict(cutoff),
    }


def tokens(text: str) -> list[str]:
    """The tokenizer spec: lower-case, then maximal runs of word characters at least 2 long (what `\\b\\w\\w+\\b` finds)."""
    return [t for t in re.findall(r'\w+', text.lower()) if len(t) >= 2]


def contributions(model: Mapping, text: str, context: Mapping[str, float]) -> dict:
    """Every term of the score: starting value, each word or word pair, each context feature, and the total z."""
    index = {t: i for i, t in enumerate(model['terms'])}
    toks = tokens(text)
    grams = toks + [' '.join(toks[i : i + 2]) for i in range(len(toks) - 1)]
    counts = Counter(g for g in grams if g in index)
    raw = {g: (1 + math.log(c)) * model['idf'][index[g]] for g, c in counts.items()}
    norm = math.sqrt(sum(v * v for v in raw.values()))
    words = {g: model['text_weights'][index[g]] * v / norm for g, v in raw.items()} if norm else {}
    ctx = model['context']
    context_part = {
        col: w * (math.log1p(context[col]) - m) / s
        for col, w, m, s in zip(ctx['columns'], ctx['weights'], ctx['mean'], ctx['scale'], strict=True)
    }
    z = model['intercept'] + sum(words.values()) + sum(context_part.values())
    return {'intercept': model['intercept'], 'words': words, 'context': context_part, 'z': z}


def score_with_spec(model: Mapping, text: str, context: Mapping[str, float]) -> float:
    z = contributions(model, text, context)['z']
    return 1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z))


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, obj) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    return file_sha256(path)


# ---------------------------------------------------------------------------------------- synthetic fixture

SYNTH_WORDS = ['alpha', 'bravo', 'delta', 'echo', 'foxtrot', 'golf', 'hotel', 'india', 'kilo', 'lima', 'mike', 'nova', 'oscar', 'papa', 'quebec', 'romeo', 'sierra', 'tango', 'victor', 'zulu']  # fmt: skip
EDGE_TEXTS = [  # tokenizer edge cases: empty, short, underscore, accents, case, digits, repeats, unknown words, long
    '', 'a', 'a b c', 'x_y alpha_bravo', 'ALPHA   alpha\tAlpha\nbravo', 'Ünïcödé délta ÉCHO', '日本語 alpha 火事', 'İSTANBUL alpha', 'ﬁre alpha',
    '12345 678 9 alpha1 alpha-bravo', 'unseenword another unseen alpha', 'alpha bravo alpha bravo alpha bravo ' * 40, 'alpha.bravo,delta;echo',
]  # fmt: skip


def synthetic_cases(seed: int = RANDOM_SEED, n_train: int = 160, n_cases: int = 60):
    """Made-up lead-like text and context values (no real transcripts): (train rows, test rows)."""
    rng = random.Random(seed)

    def doc(important: bool) -> str:
        bias = SYNTH_WORDS[:7] if important else SYNTH_WORDS[7:]
        return ' '.join(rng.choice(bias if rng.random() < 0.7 else SYNTH_WORDS) for _ in range(rng.randint(3, 25)))

    def ctx() -> dict:
        return {name: rng.choice([0, 0, 1, 2, 5, 37, 120, 1440]) * rng.random() for name in FEATURES}

    train = [(doc(y := rng.random() < 0.3), ctx(), int(y)) for _ in range(n_train)]
    cases = [(doc(rng.random() < 0.5), ctx(), 0) for _ in range(n_cases)] + [(t, ctx(), 0) for t in EDGE_TEXTS]
    return train, cases


def build_fixture() -> dict:
    train, cases = synthetic_cases()
    fitted = fit_model([t for t, _, _ in train], [c for _, c, _ in train], [y for _, _, y in train], use_text=True, use_context=True)
    model = export_model(
        fitted, model_id='synthetic', recipe='synthetic fixture for parity tests', cutoff={'value': 0.5, 'note': 'synthetic'}, trained_on={'rows': len(train), 'note': 'synthetic text, no real leads'}
    )  # fmt: skip
    scores = fitted.scores([t for t, _, _ in cases], [c for _, c, _ in cases])
    return {'model': model, 'cases': [{'text': t, 'context': c, 'score': s} for (t, c, _), s in zip(cases, scores, strict=True)]}


def build_context_fixture(seed: int = RANDOM_SEED, n: int = 220) -> dict:
    """Synthetic openings by one dispatcher (plus another's, which `own` must ignore) with the Python features for each."""
    from datetime import UTC, datetime, timedelta

    from leadml.features import View, build_features, parse_lead

    rng = random.Random(seed)
    sources = ['synth sys - tg 1', 'Synth Sys - TG 2', 'other (x) - tg 3']
    categories = ['General Fire', 'Smoke Water Damage', 'General Fire Smoke Water Damage', 'Structure Fire']
    counties = [('Erie', 'New York'), ('  Kent ', 'Michigan'), ('', ''), ('Ünï', 'Ohio')]
    t = 1_796_000_000_000
    events, views, leads, examples = [], [], {}, []
    for i in range(n):
        t += rng.choice([0, 0, 1000, 60_000, 5 * 60_000, 40 * 60_000, 3 * 3_600_000, 30 * 3_600_000]) + rng.randint(0, 999)
        who = 'ap001' if rng.random() < 0.7 else 'ap002'
        lead_id = 1000 + i if rng.random() < 0.85 else 1000 + rng.randint(0, max(0, i))  # some repeats of an earlier lead id
        county, state = rng.choice(counties)
        kind = rng.random()
        if kind < 0.75:
            blob = f'\n  ({rng.choice(sources)})\n\n  Alert Category - {rng.choice(categories)}\n\n  Alert Keywords - fire\n\n  Transcript - alpha bravo\x1cdelta\x85\n\n-'
        elif kind < 0.9:
            blob = f'Incident feed {rng.choice(["https://CAD.Example.com/x", "http://other.example.org/y", "no link here"])} Smoke Water Damage'
        else:
            blob = 'free text with no structure ( Alert Category - missing )'
        radio = datetime.fromtimestamp((t - rng.randint(0, 90) * 60_000) / 1000, UTC) + timedelta(hours=-5)
        header = rng.choice([f'{lead_id} {radio:%Y-%b-%d %H:%M}', f'{lead_id} {radio:%Y-%b-%d %H:%M}\n', f'{lead_id} no time here', ''])
        body = {'blob_text': blob, 'county': county, 'state': state}
        sha = f'sha{i}'
        leads[sha] = parse_lead(body, header)
        events.append({'who': who, 'lead_id': lead_id, 'at': t, 'header': header, 'body': body})
        views.append(View(lead_id, who, t, sha))
        examples.append({'snapshot_sha256': sha, 'predicted_at': t, 'dispatcher_id': who, 'lead_id': lead_id})
    first = {}  # build_features expects first openings per (lead, dispatcher), as the dataset has
    for v in sorted(views, key=lambda v: v.viewed_at):
        first.setdefault((v.lead_id, v.dispatcher_id), v)
    kept = [x for x in examples if first[(x['lead_id'], x['dispatcher_id'])].snapshot_sha256 == x['snapshot_sha256']]
    expected = {x['snapshot_sha256']: f for x, f in zip(kept, build_features(kept, list(first.values()), leads, 'own'), strict=True)}
    cases = [
        {'dispatcher': e['who'], 'lead_id': e['lead_id'], 'at': e['at'], 'header': e['header'], 'body': e['body'],
         'lead': dict(leads[f'sha{i}']._asdict()), 'features': expected.get(f'sha{i}')}
        for i, e in enumerate(events)
    ]  # fmt: skip
    return {'dispatcher': 'ap001', 'cases': cases}


# ---------------------------------------------------------------------------------------- real model


def build_real() -> tuple[dict, dict]:
    """The deployable recipe trained on every development lead dispositioned before TEST_START; plus a golden file of real leads."""
    from leadml.build import build
    from leadml.checks import failed_checks
    from leadml.data import latest_snapshot
    from leadml.dataset import load_examples
    from leadml.features import build_features, load_context
    from leadml.registry import load_registry
    from leadml.split import labelled_before

    snapshot = latest_snapshot()
    con, digest, checks = build(snapshot)
    if failed := failed_checks(checks):
        raise SystemExit(f'dataset rejected: {failed}')
    benchmark = 'bench-2026-12-05'
    if digest != load_registry()['benchmarks'][benchmark]['examples_digest']:
        raise SystemExit(f'examples digest {digest} is not benchmark {benchmark}')
    try:
        rows = load_examples(con)
        views, leads = load_context(con)
    finally:
        con.close()
    assert max(r['predicted_at'] for r in rows) < TEST_START_MS, 'a test-window lead was loaded'
    ctx = {r['decision_event_id']: f for r, f in zip(rows, build_features(rows, views, leads, 'own'), strict=True)}
    train = labelled_before(rows, TEST_START)
    fitted = fit_model(
        [r['transcript'] for r in train],
        [ctx[r['decision_event_id']] for r in train],
        [r['label'] for r in train],
        use_text=True,
        use_context=True,
    )
    run = json.loads((RUNS_DIR / CUTOFF_RUN).read_text(encoding='utf-8'))
    level = next(t for t in run['metrics']['transferred_cutoff'] if t['safety_level'] == SAFETY_LEVEL)
    model = export_model(
        fitted,
        model_id='text+context_own',
        recipe='TF-IDF word 1-2-grams + 8 context features (own), logistic regression (balanced classes)',
        cutoff={
            'value': level['cutoff_from_folds'],
            'safety_level': SAFETY_LEVEL,
            'source_run': CUTOFF_RUN,
            'note': 'read off earlier folds, applied unchanged; the model here is refit on more days, so the live label share must be monitored',
        },
        trained_on={'snapshot': snapshot.name, 'benchmark': benchmark, 'examples_digest': digest, 'rows': len(train), 'labelled_before': TEST_START},
    )  # fmt: skip
    rng = random.Random(RANDOM_SEED)
    pick = rng.sample(range(len(rows)), 500)
    texts = [rows[i]['transcript'] for i in pick]
    contexts = [ctx[rows[i]['decision_event_id']] for i in pick]
    golden = {
        'model_sha256': None,
        'cases': [{'text': t, 'context': c, 'score': s} for t, c, s in zip(texts, contexts, fitted.scores(texts, contexts), strict=True)],
    }
    return model, golden


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--fixture', action='store_true', help='write the synthetic fixture for tests/fixtures')
    args = parser.parse_args(argv)
    if args.fixture:
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(build_fixture(), ensure_ascii=False, indent=1), encoding='utf-8')
        CONTEXT_FIXTURE.write_text(json.dumps(build_context_fixture(), ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'wrote {FIXTURE} and {CONTEXT_FIXTURE}')
        return
    model, golden = build_real()
    sha = write_json(EXPORT_DIR / 'model.json', model)
    golden['model_sha256'] = sha
    write_json(EXPORT_DIR / 'golden-local.json', golden)
    size = (EXPORT_DIR / 'model.json').stat().st_size
    print(f'model.json {size / 1e6:.2f} MB, {len(model["terms"]):,} terms, sha256 {sha}')


if __name__ == '__main__':
    sys.exit(main())
