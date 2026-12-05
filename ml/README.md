# ML research and pipeline

Part of the [AlertPage project](../README.md). Learns, from the dispatcher's recorded decisions, which
leads need attention (Send Supervisor) and which are noise (Mark As Duplicate, Do Not Send), predicted at
the moment a lead is first opened. Classical ML (scikit-learn), not an LLM. Everything runs on the local
laptop: the data contains transcripts and chat and is never uploaded.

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
uv run pytest                                   # tests
uv run ruff check . && uv run ruff format .     # lint and format
```

The report is one static HTML page (inline SVG, no scripts): open it in a browser, print it to PDF, or
publish it as a static page. Regenerating it changes only its footer.

## Rules

- Target: Send Supervisor (1) vs noise (0), from confirmed decisions.
- Inputs only from before the lead's first opening; anything after it is leakage.
- Evaluation is chronological; missed Send Supervisor leads (with an upper bound) are reported first.
- Run records are never edited, overwritten or deleted; a re-run names the run it replaces.
- Run records and git never contain transcript, note or chat text.

The full design, decisions and research log live in the local `docs/` folder
(`docs/architecture/ml-pipeline.md`, `docs/research/ml-log.md`).
