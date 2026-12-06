# ML research and pipeline

Part of the [AlertPage project](../README.md). Learns, from the dispatcher's recorded decisions, which
leads need attention (Send Supervisor) and which are noise (Mark As Duplicate, Do Not Send), predicted at
the moment a lead is first opened. Classical ML (scikit-learn), not an LLM. Everything runs on the local
laptop: the data contains transcripts and chat and is never uploaded.

The models are called **Argus** (machine id `argus`). The name comes from Argus Panoptes, the hundred-eyed
giant of Greek myth who never stopped watching: some eyes slept while others stayed open.

## Models, runs and benchmarks

`registry.json` keeps three identifiers apart:

- **Run**: one execution of an experiment, `runs/<time>-<experiment>.json`. Runs are never renamed.
- **Candidate**: `argus-0.N` ("Argus 0.N"), one model recipe plus the run result that is its evidence.
  The first is Argus 0.1: Text + all context (TF-IDF word 1-2-grams + 8 context features, logistic
  regression), measured in run `2026-12-05T172614-003_context_features`. It uses the other dispatcher's
  activity, which the dispatcher's browser cannot see, so it is a research result, not deployable. The deployable
  baseline is Argus (current), the text plus the dispatcher's own activity; it is not registered yet.
- **Release**: `argus-N.M` from 1.0 on, a trained model registered from a clean commit with its file hash.
  None exist yet.

Every candidate and release names a **benchmark**: a pinned snapshot, examples digest and split. Models are
compared only on the same benchmark. `uv run pytest` checks the registry (`leadml/registry.py`).

Development benchmarks (slices A and B, shown in the report as check periods 1 and 2) hold every result in the report. The held-out **test** benchmark
`test-2026-12-06-16` covers leads first opened from 6 to 16 December 2026 (UTC). Its definition was frozen
before the data existed; its data is recorded after an export on or after 22 December. Development code
builds examples only from before 6 December, and nothing can be evaluated on the test window until a release
candidate is frozen.

## Setup

One environment for everything, managed by [uv](https://docs.astral.sh/uv/):

```bash
cd ml
uv sync
```

## Data

Snapshots of the D1 database are exported by hand into `captures/db/` (not in git):

```bash
cd server
npx wrangler d1 export apc_core --remote --output ../captures/db/apc_core-<date>.sql
```

The `.sql` is then loaded into a `.sqlite` file of the same name, in one transaction (done by hand so far;
there is no loader script yet). `uv run python -m leadml` builds the
examples table (`captures/db/<snapshot>.ml.sqlite`) from the newest snapshot and runs the data checks;
it exits non-zero if a hard check fails.

## Layout

```
leadml/        reusable package: config, data access, dataset, checks, split, features, models,
               evaluate (metrics, intervals, curves), tracking (run records), report
experiments/   one script per experiment (NNN_name.py), in git
registry.json  Argus candidates, releases and benchmarks, in git
runs/          one JSON run record per run, in git: identifiers, parameters, aggregated results only
tests/         uv run pytest
report/        generated HTML report (not in git)
```

Per-lead scores of each run are saved to `captures/runs/<run>.npz` (local only).

## Commands

```bash
uv run python -m leadml                         # build the dataset and run the checks
uv run python experiments/003_context_features.py   # run an experiment; writes runs/<time>-<name>.json
uv run python -m leadml.report                  # report/index.html from all run records
uv run python -m leadml.export                  # model.json for the extension (ml/export, local only); --fixture rewrites tests/fixtures; `node tools/build-release.mjs` copies it into the zip as model/argus-model.json
uv run pytest                                   # tests
uv run ruff check . && uv run ruff format .     # lint and format
```

The report is one static HTML page (inline SVG, no scripts): a plain-language story about the deployable model,
then an appendix with every experiment. Open it in a browser, print it to PDF, or publish it as a static page. Regenerating it changes only its footer.

## Rules

- Target: Send Supervisor (1) vs noise (0), from confirmed decisions.
- Inputs only from before the lead's first opening; anything after it is leakage.
- Evaluation is chronological; missed Send Supervisor leads (with an upper bound) are reported first.
- Run records are never edited, overwritten or deleted; a re-run names the run it replaces.
- Run records and git never contain transcript, note or chat text.

The full design, decisions and research log live in the local `docs/` folder
(`docs/architecture/ml-pipeline.md`, `docs/research/ml-log.md`).
