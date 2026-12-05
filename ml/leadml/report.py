"""The experiment report: one static HTML page of figures and tables, built only from run records.

    uv run python -m leadml.report        ->  ml/report/index.html (not in git; regenerate any time)

Reads ml/runs/*.json. Schema-1 runs are listed but not plotted. Figures use the newest run of each
experiment on the newest examples digest; runs on different data are never drawn on one axis
(`same_data`). Inline SVG, no scripts, no external files: opens offline, prints to PDF from the browser,
and can be published as a static page. Styling rules: docs/architecture/ml-pipeline.md section 6.
"""

import io
import json
import logging
import subprocess
from datetime import UTC, datetime
from html import escape
from pathlib import Path

import matplotlib

matplotlib.use('svg')
logging.getLogger('matplotlib.font_manager').setLevel(logging.ERROR)  # missing fallback fonts are expected
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

from leadml.config import REGISTRY_FILE, REPO_ROOT, REPORT_DIR, RUNS_DIR, VALIDATION_START  # noqa: E402
from leadml.registry import load_registry, role  # noqa: E402

# Earthy hues on the dark surface: teal, ochre, sage, dusty rose, terracotta. Checked with the dataviz
# validate_palette.js (dark, surface #191919, all pairs): all >= 3:1 contrast and >= 15 normal-vision
# separation; colour-blind separation is in the 6-8 floor band, so every model also has its own marker.
PALETTE = ('#3FAFA9', '#BF9506', '#4B853E', '#B54481', '#D44F13')
MARKERS = ('o', 's', '^', 'D', 'v')
BASELINE_MODELS = {'always_noise'}  # drawn in grey: references, not candidates
BG, INK, MUTED, GRID, BASELINE_COLOR = '#191919', '#ECE7DE', '#9C968C', '#2F2C29', '#8C8882'
SEQUENTIAL = LinearSegmentedColormap.from_list('teal', ['#232120', PALETTE[0]])  # one hue, dark to bright
LABELS = {  # model_id -> name shown in figures and tables; build_report adds registry candidates (argus-0.1 -> Argus 0.1)
    'always_noise': 'Always noise',
    'text': 'Text',
    'context_own': 'Own context',
    'context_all': 'All context',
    'text+context_own': 'Text + own context',
    'text+context_all': 'Text + all context',
}
GROUP_LABELS = {
    'text': 'text',
    'lead_fields': 'lead fields',
    'source_novelty': 'source novelty',
    'county_cat_novelty': 'county + category novelty',
}


def display_name(model_id: str) -> str:
    return LABELS.get(model_id, model_id)


WIDTH, PANEL_HEIGHT = 6.6, 2.55  # inches; one full-width figure per row of panels
WORKLOAD_MAX_MISS_SHARE = 0.2  # workload figures show 0-20% of Send Supervisor leads missed

plt.rcParams.update(
    {
        'font.family': ['Arial', 'Helvetica', 'Liberation Sans', 'DejaVu Sans'],  # metrics from Arial on Windows; SVG lists the fallbacks
        'font.size': 8.5,
        'axes.titlesize': 8.5,
        'axes.labelsize': 8.5,
        'figure.facecolor': BG,
        'axes.facecolor': BG,
        'savefig.facecolor': BG,
        'text.color': INK,
        'legend.labelcolor': INK,
        'axes.edgecolor': MUTED,
        'axes.labelcolor': INK,
        'axes.linewidth': 0.6,
        'axes.spines.top': False,
        'axes.spines.right': False,
        'axes.grid': True,
        'grid.color': GRID,
        'grid.linewidth': 0.5,
        'axes.axisbelow': True,
        'xtick.color': MUTED,
        'ytick.color': MUTED,
        'xtick.labelcolor': INK,
        'ytick.labelcolor': INK,
        'xtick.major.width': 0.6,
        'ytick.major.width': 0.6,
        'lines.linewidth': 1.5,
        'lines.markersize': 4.5,
        'legend.frameon': False,
        'legend.fontsize': 8,
        'svg.fonttype': 'none',  # real text in the SVG: selectable, searchable, crisp in print
        'svg.hashsalt': 'alertpage-report',  # stable element ids: regenerating changes nothing but the footer
    }
)


# ---------- run records ----------


def load_runs(runs_dir: Path = RUNS_DIR) -> list[dict]:
    """Every run record, oldest first, with its file name under 'file'."""
    runs = []
    for path in runs_dir.glob('*.json'):
        record = json.loads(path.read_text(encoding='utf-8'))
        record['file'] = path.name
        runs.append(record)
    return sorted(runs, key=lambda r: (r['created_at'], r['file']))


def current_runs(runs: list[dict]) -> list[dict]:
    """Newest schema-2 run of each experiment, on the examples digest of the newest schema-2 run."""
    v2 = [r for r in runs if r.get('schema_version', 1) >= 2]
    if not v2:
        raise SystemExit('no schema-2 run records to report')
    digest = v2[-1]['examples_digest']
    latest = {r['experiment']: r for r in v2 if r['examples_digest'] == digest}
    return sorted(latest.values(), key=lambda r: r['experiment'])


def same_data(records: list[dict]) -> list[dict]:
    """Refuse to put runs on one axis unless they scored the same examples (same digest)."""
    digests = {r['examples_digest'] for r in records}
    if len(digests) > 1:
        raise ValueError(f'runs on different data cannot share a figure: {sorted(digests)}')
    return records


def run_status(run: dict, runs: list[dict], current: list[dict]) -> str:
    if run in current:
        return 'plotted'
    if by := next((r['file'] for r in runs if r.get('supersedes') == run['file']), None):
        return f'superseded by {by[:17]}'
    if run.get('schema_version', 1) < 2:
        return 'schema 1, not plotted'
    if run['examples_digest'] != current[0]['examples_digest']:
        return 'other data'
    return 'replaced by a newer run'


def eval_results(records: list[dict]) -> dict[tuple[str, str, str], dict]:
    """(model_id, slice, split) -> result, later runs replacing earlier ones."""
    out = {}
    for record in sorted(same_data(records), key=lambda r: r['created_at']):
        for res in record['results']:
            out[res['model_id'], res['slice'], res['split']] = res
    return out


def with_candidates(records: list[dict], registry: dict) -> list[dict]:
    """Show a candidate's evidence run under the candidate's id (text+context_all -> argus-0.1).

    Only the registered evidence run is relabelled; the same recipe in other runs (learning curve, ablation)
    keeps its recipe name. Returns copies: run records on disk are never changed.
    """
    out = []
    for r in records:
        if c := next((c for c in registry['candidates'] if c['evidence_run'] == r['file']), None):

            def rename(m: str, c: dict = c) -> str:
                return c['id'] if m == c['model_id'] else m

            r = {
                **r,
                'results': [{**res, 'model_id': rename(res['model_id'])} for res in r['results']],
                'comparisons': [{**x, 'base': rename(x['base']), 'other': rename(x['other'])} for x in r['comparisons']],
                'params': {**r['params'], 'reference_model': rename(r['params'].get('reference_model'))},
            }
        out.append(r)
    return out


def model_styles(runs: list[dict]) -> dict[str, tuple[str, str]]:
    """model_id -> (colour, marker), fixed by first appearance across all runs so colours never move."""
    styles, i = {}, 0
    for record in runs:
        for res in record.get('results', []):
            m = res['model_id']
            if m in styles or res.get('removed_group'):
                continue
            if m in BASELINE_MODELS:
                styles[m] = (BASELINE_COLOR, 'x')
                continue
            if i == len(PALETTE):
                raise ValueError('more models than palette colours: fold some into small multiples rather than generating hues')
            styles[m] = (PALETTE[i], MARKERS[i])
            i += 1
    return styles


# ---------- drawing helpers ----------


def _svg(fig: plt.Figure) -> str:
    buffer = io.StringIO()
    fig.savefig(buffer, format='svg', bbox_inches='tight', metadata={'Date': None})
    plt.close(fig)
    svg = buffer.getvalue()
    return svg[svg.index('<svg') :]


def _panels(rows: int, cols: int, height: float = PANEL_HEIGHT, **kw) -> tuple[plt.Figure, list[list[plt.Axes]]]:
    fig, axes = plt.subplots(rows, cols, figsize=(WIDTH, height * rows), squeeze=False, **kw)
    return fig, axes


def _slice_title(ax: plt.Axes, letter: str, slice_name: str, res: dict | None) -> None:
    size = f' · n = {res["n"]:,}, {res["positives"]} Send Supervisor' if res else ''
    ax.set_title(f'({letter}) Slice {slice_name}{size}', loc='left', color=INK)


def _legend(fig: plt.Figure, models: list[str], styles: dict, extra: list[Line2D] = ()) -> None:
    handles = [Line2D([], [], color=styles[m][0], marker=styles[m][1], label=display_name(m)) for m in models] + list(extra)
    fig.legend(
        handles=handles, loc='lower center', bbox_to_anchor=(0.5, 1.0), ncol=min(len(handles), 6), columnspacing=1.2, handlelength=1.8
    )


def _pct(x: float) -> str:
    return f'{x:.0%}' if x >= 0.01 or x == 0 else f'{x:.1%}'


def _letters():
    return iter('abcdefghijklmnop')


# ---------- figures: each returns (svg, caption html) ----------


def fig_model_comparison(results: dict, styles: dict) -> tuple[str, str]:
    slices = sorted({s for _, s, _ in results})
    models = [m for m in styles if any((m, s, 'eval') in results for s in slices)]
    fig, axes = _panels(2, len(slices), height=0.28 * len(models) + 0.8, sharey=True)
    letters = _letters()
    for row, (metric, label, lo) in enumerate((('average_precision', 'Average precision', 0), ('roc_auc', 'ROC-AUC', 0.4))):
        for col, s in enumerate(slices):
            ax = axes[row][col]
            for y, m in enumerate(models):
                color, marker = styles[m]
                for split, face, dy in (('train', BG, 0.22), ('eval', color, 0)):
                    if (res := results.get((m, s, split))) is None:
                        continue
                    ci = res[f'{metric}_ci95']
                    ax.errorbar(
                        res[metric], y + dy, xerr=[[res[metric] - ci[0]], [ci[1] - res[metric]]], fmt=marker, color=color,
                        mfc=face, mec=color, elinewidth=0.9, capsize=2, clip_on=False,
                    )  # fmt: skip
            any_eval = next(results[k] for k in results if k[1] == s and k[2] == 'eval')
            chance = any_eval['positives'] / any_eval['n'] if metric == 'average_precision' else 0.5
            ax.axvline(chance, color=MUTED, ls=(0, (3, 2)), lw=0.8)
            ax.set_xlim(lo, 1.03)  # room for markers at 1.0
            ax.set_yticks(range(len(models)), [display_name(m) for m in models])
            ax.set_ylim(len(models) - 0.5, -0.5)
            ax.grid(axis='y', visible=False)
            ax.set_xlabel(label)
            _slice_title(ax, next(letters), s, any_eval)
    fig.legend(
        handles=[
            Line2D([], [], color=INK, marker='o', ls='', label='scored leads (95% CI)'),
            Line2D([], [], color=INK, marker='o', mfc=BG, ls='', label='training leads, in-sample'),
            Line2D([], [], color=MUTED, ls=(0, (3, 2)), lw=0.8, label='chance'),
        ],
        loc='lower center', bbox_to_anchor=(0.5, 1.0), ncol=3,
    )  # fmt: skip
    fig.tight_layout()
    caption = (
        'Average precision and ROC-AUC for each model. Filled markers are scores on leads the model never saw in training, '
        'with 95% bootstrap intervals from 1,000 resamples. Hollow markers are the same model on its own training leads. '
        'The dashed line is chance.'
    )
    return _svg(fig), caption


def fig_gain(records: list[dict], styles: dict) -> tuple[str, str] | None:
    comps = [c for r in same_data(records) for c in r['comparisons']]
    if not comps:
        return None
    title_base = ' / '.join(dict.fromkeys(c['base'] for c in comps))
    slices = sorted({c['slice'] for c in comps})
    others = list(dict.fromkeys(c['other'] for c in comps))
    fig, axes = _panels(1, len(slices), height=0.3 * len(others) + 0.9, sharex=True, sharey=True)
    letters = _letters()
    for col, s in enumerate(slices):
        ax = axes[0][col]
        for y, other in enumerate(others):
            c = next((c for c in comps if c['slice'] == s and c['other'] == other), None)
            if c is None:
                continue
            color, marker = styles.get(other, (INK, 'o'))
            d, (lo, hi) = c['ap_diff'], c['ci95']
            ax.errorbar(d, y, xerr=[[d - lo], [hi - d]], fmt=marker, color=color, elinewidth=0.9, capsize=2)
        ax.axvline(0, color=MUTED, lw=0.8)
        ax.set_yticks(range(len(others)), [display_name(o) for o in others])
        ax.set_ylim(len(others) - 0.5, -0.5)
        ax.grid(axis='y', visible=False)
        ax.set_xlabel(f'Difference in average precision vs {display_name(title_base)}')
        ax.set_title(f'({next(letters)}) Slice {s}', loc='left', color=INK)
    fig.tight_layout()
    caption = (
        f'Change in average precision over the {escape(display_name(title_base))} model, measured on the same scored leads, '
        'with 95% paired bootstrap intervals.'
    )
    return _svg(fig), caption


def fig_curves(results: dict, styles: dict, kind: str) -> tuple[str, str]:
    slices = sorted({s for _, s, _ in results})
    fig, axes = _panels(1, len(slices), height=3.0, sharey=True)
    letters = _letters()
    for col, s in enumerate(slices):
        ax = axes[0][col]
        for m, (color, _) in styles.items():
            if (res := results.get((m, s, 'eval'))) is None or (m in BASELINE_MODELS):
                continue
            if kind == 'pr':
                x, y = res['curves']['pr']['recall'], res['curves']['pr']['precision']
                ax.plot(x, y, color=color, drawstyle='steps-post', lw=1.5, label=display_name(m))
            else:
                x, y = res['curves']['roc']['fpr'], res['curves']['roc']['tpr']
                ax.plot(x, y, color=color, drawstyle='steps-post', lw=1.5, label=display_name(m))
        any_eval = next(results[k] for k in results if k[1] == s and k[2] == 'eval')
        if kind == 'pr':
            ax.axhline(any_eval['positives'] / any_eval['n'], color=MUTED, ls=(0, (3, 2)), lw=0.8)
            ax.set(xlabel='Recall (share of Send Supervisor leads kept)', ylabel='Precision' if col == 0 else None)
        else:
            ax.plot([0, 1], [0, 1], color=MUTED, ls=(0, (3, 2)), lw=0.8)
            ax.set(xlabel='False positive rate (noise kept for review)', ylabel='True positive rate (recall)' if col == 0 else None)
        ax.set(xlim=(0, 1), ylim=(0, 1.02))
        ax.set_aspect('equal' if kind == 'roc' else 'auto')
        _slice_title(ax, next(letters), s, any_eval)
    shown = [m for m in styles if m not in BASELINE_MODELS and any((m, s, 'eval') in results for s in slices)]
    fig.legend(
        handles=[Line2D([], [], color=styles[m][0], lw=1.8, label=display_name(m)) for m in shown],
        loc='lower center', bbox_to_anchor=(0.5, 1.0), ncol=len(shown), columnspacing=1.2, handlelength=1.8,
    )  # fmt: skip
    fig.tight_layout()
    if kind == 'pr':
        caption = (
            'Precision-recall curves on the scored leads. The dashed line is chance, the share of Send Supervisor leads. '
            'Areas under the curves are in Figure 1.'
        )
    else:
        caption = 'ROC curves on the scored leads. The dashed diagonal is chance. Areas under the curves are in Figure 1.'
    return _svg(fig), caption


def fig_workload(results: dict, styles: dict) -> tuple[str, str]:
    slices = sorted({s for _, s, _ in results})
    fig, axes = _panels(2, len(slices), height=2.3, sharex='col', sharey=True)
    letters = _letters()
    rows = (('leads_cleared_share', 'Leads cleared (%)'), ('noise_hours_cleared_share', 'Noise handling time cleared (%)'))
    for row, (key, label) in enumerate(rows):
        for col, s in enumerate(slices):
            any_eval = next(results[k] for k in results if k[1] == s and k[2] == 'eval')
            ax = axes[row][col]
            for m, (color, _) in styles.items():
                if (res := results.get((m, s, 'eval'))) is None:
                    continue
                w = res['curves']['workload']
                x = [100 * k / res['positives'] for k in w['missed']]
                ax.plot(x, [100 * v for v in w[key]], color=color, drawstyle='steps-post', lw=1.5, label=m)
            ax.set(xlim=(0, 100 * WORKLOAD_MAX_MISS_SHARE), ylim=(0, 100))
            ax.set_ylabel(label if col == 0 else None)
            if row == 1:
                ax.set_xlabel('Send Supervisor leads missed (%)')
                ax.set_title(f'({next(letters)}) Slice {s}', loc='left', color=INK)
            else:
                _slice_title(ax, next(letters), s, any_eval)
    _legend(fig, [m for m in styles if any((m, s, 'eval') in results for s in slices)], styles)
    fig.tight_layout()
    caption = (
        'Work removed if every lead scoring below a threshold were cleared without review: the share of leads (top) and of '
        f'time spent on noise (bottom), against the share of Send Supervisor leads missed, up to {WORKLOAD_MAX_MISS_SHARE:.0%}. '
        'Thresholds are chosen on these same leads, so the curves are optimistic. Table 1 gives upper bounds on the true miss rate.'
    )
    return _svg(fig), caption


def fig_confusion(results: dict, model: str) -> tuple[str, str]:
    slices = sorted({s for m, s, sp in results if m == model and sp == 'eval'})
    ops = results[model, slices[0], 'eval']['operating_points']
    fig, axes = _panels(len(slices), len(ops), height=1.75)
    letters = _letters()
    for row, s in enumerate(slices):
        for col, op in enumerate(results[model, s, 'eval']['operating_points']):
            ax = axes[row][col]
            c = op['confusion']
            counts = [[c['tp'], c['fn']], [c['fp'], c['tn']]]
            shares = [[v / max(1, sum(r)) for v in r] for r in counts]
            ax.imshow(shares, cmap=SEQUENTIAL, vmin=0, vmax=1)
            for i in range(2):
                for j in range(2):
                    ax.text(j, i, f'{counts[i][j]:,}\n{_pct(shares[i][j])}', ha='center', va='center',
                            color=BG if shares[i][j] > 0.6 else INK, fontsize=8)  # fmt: skip
            ax.set_xticks([0, 1], ['Keep', 'Clear'])
            ax.set_yticks([0, 1], ['Send Supervisor', 'Noise'] if col == 0 else ['', ''])
            ax.tick_params(length=0)
            ax.grid(False)
            for spine in ax.spines.values():
                spine.set_visible(False)
            ax.set_title(f'({next(letters)}) {s}: recall ≥ {op["recall_target"]:.0%}', loc='left', color=INK)
    fig.tight_layout()
    caption = (
        f"Confusion matrices of {escape(display_name(model))} at three recall targets. Rows are the dispatcher's decision and "
        'columns are what the model would do; each cell gives the count and its share of the row. Thresholds are chosen on '
        'these same leads, so the results are optimistic.'
    )
    return _svg(fig), caption


def fig_calibration(results: dict, model: str, styles: dict) -> tuple[str, str]:
    slices = sorted({s for m, s, sp in results if m == model and sp == 'eval'})
    fig, axes = _panels(1, len(slices), height=3.0, sharey=True)
    letters = _letters()
    color, marker = styles[model]
    for col, s in enumerate(slices):
        ax = axes[0][col]
        res = results[model, s, 'eval']
        cal = res['curves']['calibration']
        lo = [o - ci[0] for o, ci in zip(cal['observed'], cal['observed_ci95'], strict=True)]
        hi = [ci[1] - o for o, ci in zip(cal['observed'], cal['observed_ci95'], strict=True)]
        ax.plot([0, 1], [0, 1], color=MUTED, ls=(0, (3, 2)), lw=0.8)
        ax.errorbar(cal['predicted'], cal['observed'], yerr=[lo, hi], fmt=f'{marker}-', color=color, elinewidth=0.9, capsize=2, lw=1.1)
        ax.set(xlim=(0, 1), ylim=(0, 1), xlabel='Mean predicted score in bin', ylabel='Observed Send Supervisor rate' if col == 0 else None)
        ax.set_aspect('equal')
        _slice_title(ax, next(letters), s, res)
    fig.tight_layout()
    n_bins = len(results[model, slices[0], 'eval']['curves']['calibration']['n'])
    caption = (
        f'Calibration of {escape(display_name(model))} on the scored leads, in {n_bins} bins with equal numbers of leads and '
        '95% Wilson intervals. The dashed diagonal marks perfect calibration. The scores have not been recalibrated.'
    )
    return _svg(fig), caption


def fig_learning_curve(record: dict, styles: dict) -> tuple[str, str]:
    res = same_data([record])[0]['results']
    slices = sorted({r['slice'] for r in res})
    models = list(dict.fromkeys(r['model_id'] for r in res))
    fig, axes = _panels(1, len(slices), height=2.9, sharey=True)
    letters = _letters()
    for col, s in enumerate(slices):
        ax = axes[0][col]
        for m in models:
            color, marker = styles[m]
            for split, ls, face in (('train', (0, (3, 2)), BG), ('eval', '-', color)):
                pts = sorted(
                    (r for r in res if r['slice'] == s and r['model_id'] == m and r['split'] == split), key=lambda r: r['train_days']
                )
                days = [r['train_days'] for r in pts]
                ax.plot(days, [r['average_precision'] for r in pts], ls=ls, marker=marker, color=color, mfc=face)
                if split == 'eval':
                    ci = [r['average_precision_ci95'] for r in pts]
                    ax.fill_between(days, [c[0] for c in ci], [c[1] for c in ci], color=color, alpha=0.24, lw=0)
        ev = next(r for r in res if r['slice'] == s and r['split'] == 'eval')
        days_all = sorted({r['train_days'] for r in res if r['slice'] == s})
        ax.set(xticks=days_all, ylim=(0, 1.05), xlabel='Days of training data', ylabel='Average precision' if col == 0 else None)
        ax.set_xlim(min(days_all) - 0.5, max(days_all) + 0.5)
        _slice_title(ax, next(letters), s, ev)
    _legend(
        fig, models, styles,
        [Line2D([], [], color=INK, label='scored leads (band: 95% CI)'),
         Line2D([], [], color=INK, ls=(0, (3, 2)), marker='o', mfc=BG, label='training leads, in-sample')],
    )  # fmt: skip
    fig.tight_layout()
    caption = (
        'Average precision against days of training data, counted from the first day and always scored on the same later '
        'leads. Solid lines are scored leads, with 95% bootstrap bands. Dashed lines are the training leads.'
    )
    return _svg(fig), caption


def fig_ablation(record: dict) -> tuple[str, str]:
    comps = same_data([record])[0]['comparisons']
    full = record['params'].get('full_model', comps[0]['base'])
    slices = sorted({c['slice'] for c in comps})
    groups = list(dict.fromkeys(c['other'].split(' - ', 1)[1] for c in comps))
    fig, axes = _panels(1, len(slices), height=0.32 * len(groups) + 0.9, sharex=True, sharey=True)
    letters = _letters()
    for col, s in enumerate(slices):
        ax = axes[0][col]
        for y, g in enumerate(groups):
            c = next(c for c in comps if c['slice'] == s and c['other'].endswith(f' - {g}'))
            d, (lo, hi) = c['ap_diff'], c['ci95']
            ax.errorbar(d, y, xerr=[[d - lo], [hi - d]], fmt='o', color=INK, elinewidth=0.9, capsize=2)
        ax.axvline(0, color=MUTED, lw=0.8)
        ax.set_yticks(range(len(groups)), [f'Without {GROUP_LABELS.get(g, g)}' for g in groups])
        ax.set_ylim(len(groups) - 0.5, -0.5)
        ax.grid(axis='y', visible=False)
        ax.set_xlabel('Change in average precision')
        full_res = next(r for r in record['results'] if r['slice'] == s and r.get('removed_group') is None)
        ax.set_title(f'({next(letters)}) Slice {s} · full model AP {full_res["average_precision"]:.3f}', loc='left', color=INK)
    fig.tight_layout()
    caption = (
        f'Change in average precision when one input group is removed from {escape(display_name(full))} and the model is '
        'refitted, with 95% paired bootstrap intervals.'
    )
    return _svg(fig), caption


def fig_history(records: list[dict], styles: dict) -> tuple[str, str] | None:
    records = sorted(same_data(records), key=lambda r: r['created_at'])
    if not records:
        return None
    slices = sorted({res['slice'] for r in records for res in r['results'] if res['split'] == 'eval'})
    fig, axes = _panels(1, len(slices), height=2.6, sharey=True)
    letters = _letters()
    models = [m for m in styles if m not in BASELINE_MODELS]
    for col, s in enumerate(slices):
        ax = axes[0][col]
        for x, r in enumerate(records):
            pts = [res for res in r['results'] if res['slice'] == s and res['split'] == 'eval' and res['model_id'] in models]
            for res in pts:
                color, marker = styles[res['model_id']]
                off = (models.index(res['model_id']) - (len(models) - 1) / 2) * 0.07
                ap, (lo, hi) = res['average_precision'], res['average_precision_ci95']
                ax.errorbar(x + off, ap, yerr=[[ap - lo], [hi - ap]], fmt=marker, color=color, elinewidth=0.9, capsize=2)
        ax.set_xticks(range(len(records)), [f'{r["experiment"][:3]}\n{r["created_at"][5:10]}' for r in records])
        ax.set_xlim(-0.5, len(records) - 0.5)
        ax.set(ylim=(0, 1), ylabel='Average precision' if col == 0 else None)
        ax.grid(axis='x', visible=False)
        ax.set_title(f'({next(letters)}) Slice {s}', loc='left', color=INK)
    _legend(fig, [m for m in models if any(res['model_id'] == m for r in records for res in r['results'])], styles)
    fig.tight_layout()
    caption = (
        'Average precision on scored leads for each evaluation run on the current data, labelled by experiment number and '
        'date, with 95% bootstrap intervals. Runs on other data appear only in Table 2.'
    )
    return _svg(fig), caption


# ---------- tables ----------


def _recall(op: dict) -> float:
    c = op['confusion']
    return c['tp'] / max(1, c['tp'] + c['fn'])


def _precision(op: dict) -> float:
    c = op['confusion']
    return c['tp'] / max(1, c['tp'] + c['fp'])


def table_operating_points(results: dict, model: str) -> str:
    rows = []
    for s in sorted({s for m, s, sp in results if m == model and sp == 'eval'}):
        res = results[model, s, 'eval']
        for op in res['operating_points']:
            rows.append(
                f'<tr><td>{s}</td><td>{op["recall_target"]:.0%}</td><td>{op["missed"]} / {res["positives"]}</td>'
                f'<td>{_recall(op):.1%}</td><td>{_precision(op):.1%}</td>'
                f'<td>{op["miss_rate_upper_95"]:.1%}</td><td>{op["leads_cleared_share"]:.1%}</td>'
                f'<td>{op["noise_hours_cleared"]:.1f} h ({op["noise_hours_cleared_share"]:.0%})</td></tr>'
            )
    return (
        '<table class="ops"><thead><tr><th>Slice</th><th>Recall target</th><th>Missed</th><th>Recall</th><th>Precision of kept</th><th>Miss rate, 95% upper bound</th>'
        f'<th>Leads cleared</th><th>Noise handling time cleared</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


def table_candidates(registry: dict, runs: list[dict]) -> str:
    by_file = {r['file']: r for r in runs}
    rows = []
    for c in registry['candidates']:
        run = by_file.get(c['evidence_run'], {})
        ap = {res['slice']: res for res in run.get('results', []) if res['model_id'] == c['model_id'] and res['split'] == 'eval'}
        cells = ''.join(
            f'<td class="nowrap">{ap[s]["average_precision"]:.3f} [{ap[s]["average_precision_ci95"][0]:.3f}, {ap[s]["average_precision_ci95"][1]:.3f}]</td>'
            if s in ap and ap[s].get('average_precision_ci95')
            else '<td>—</td>'
            for s in ('A', 'B')
        )
        rows.append(
            f'<tr><td>{escape(c["name"])}</td><td>{escape(c["recipe"])}</td><td class="mono">{escape(c["benchmark"])}</td>'
            f'<td class="mono">{escape(c["evidence_run"][:-5])}</td>{cells}</tr>'
        )
    return (
        '<table><thead><tr><th>Candidate</th><th>Recipe</th><th>Benchmark</th><th>Evidence run</th>'
        f'<th>AP, slice A</th><th>AP, slice B</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


def table_benchmarks(registry: dict) -> str:
    rows = []
    for bid, b in registry['benchmarks'].items():
        if role(b) == 'test':
            w = b['definition']['window_utc']
            data = f'Leads first opened from {w["start"][:10]} up to {w["end_exclusive"][:10]} (exclusive), UTC'
            status = (
                f'Definition frozen {b["defined"]}; data pending; not evaluated' if b['status'] == 'defined' else 'Frozen; not evaluated'
            )
            rows.append(
                f'<tr><td class="mono">{escape(bid)}</td><td>Held-out test</td><td>{escape(data)}</td><td>{escape(status)}</td></tr>'
            )
        else:
            data = f'{b["snapshot"]}, examples digest {b["examples_digest"]}'
            rows.append(
                f'<tr><td class="mono">{escape(bid)}</td><td>Development</td><td>{escape(data)}</td><td>Every result in this report</td></tr>'
            )
    return (
        f'<table><thead><tr><th>Benchmark</th><th>Role</th><th>Data</th><th>Status</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


def table_runs(runs: list[dict], current: list[dict]) -> str:
    rows = []
    for r in reversed(runs):
        commit = r['git_commit'][:7] + (' +changes' if r.get('git_dirty') else '')
        n_res = len(r.get('results', []))
        rows.append(
            f'<tr><td class="mono">{escape(r["file"][:-5])}</td><td>{escape(r.get("kind", "—"))}</td>'
            f'<td>{r.get("schema_version", 1)}</td><td class="mono">{escape(r["examples_digest"])}</td>'
            f'<td class="mono">{escape(commit)}</td><td>{n_res or "—"}</td><td>{escape(run_status(r, runs, current))}</td></tr>'
        )
    return (
        '<table><thead><tr><th>Run</th><th>Kind</th><th>Schema</th><th>Examples digest</th><th>Code</th>'
        f'<th>Results</th><th>Status</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


# ---------- page ----------

CSS = """
:root {
  color-scheme: dark; -webkit-print-color-adjust: exact; print-color-adjust: exact;
  --bg: #191919; --heading: #EDE9E2; --body: #C2BCB3; --muted: #8F8981; --rule: rgba(255, 255, 255, 0.08);
  --chip: rgba(255, 255, 255, 0.075); --link: #7FB0E6; --accent: #D97757;
  --s1: 4px; --s2: 8px; --s3: 16px; --s4: 24px; --s5: 32px; --s6: 48px; --s7: 64px; --s8: 96px;
  --serif: Charter, 'Iowan Old Style', 'Sitka Text', Cambria, Georgia, serif;
  --sans: system-ui, 'Segoe UI', -apple-system, Helvetica, Arial, sans-serif;
  --mono: 'Cascadia Mono', Consolas, ui-monospace, 'SFMono-Regular', Menlo, monospace;
}
html, body { margin: 0; background: var(--bg); }
body { color: var(--body); font: 15px/1.65 var(--sans); -webkit-font-smoothing: antialiased; }
main { max-width: 760px; margin: 0 auto; padding: 0 var(--s5) var(--s8); }
a { color: var(--link); text-decoration: none; } a:hover { text-decoration: underline; }
code { font: 0.86em/1 var(--mono); background: var(--chip); color: var(--heading); padding: 2px 5px; border-radius: 4px; }

header { text-align: center; padding: var(--s8) 0 var(--s7); }
.kicker { font-size: 12.5px; letter-spacing: 0.04em; color: var(--muted); margin: 0 0 var(--s3); }
h1 { font: 600 32px/1.2 var(--serif); color: var(--heading); margin: 0 0 var(--s3); letter-spacing: -0.01em; }
.subtitle { font-size: 16.5px; color: var(--body); margin: 0 auto var(--s4); max-width: 560px; }
.meta { font-size: 13px; line-height: 2; color: var(--muted); margin: 0 auto; max-width: 620px; }

section { margin-top: var(--s7); padding-top: var(--s7); border-top: 1px solid rgba(255, 255, 255, 0.12); }
h1, h2, h3 { font-variant-numeric: lining-nums; }
h2 { font: 600 21px/1.25 var(--serif); color: var(--heading); margin: 0 0 var(--s5); }
h2 .num { color: var(--accent); margin-right: 0.45em; font: inherit; }
h3 { font: 600 16.5px/1.3 var(--serif); color: var(--heading); margin: var(--s7) 0 var(--s3); }
h2 + .block h3 { margin-top: 0; }

.block { margin: 0; }
figure { margin: 0; break-inside: avoid; }
figure svg { width: 100%; height: auto; display: block; }
figcaption { font-size: 13px; line-height: 1.6; color: var(--muted); margin-top: var(--s3); max-width: 640px; }
figcaption .label { color: var(--body); font-weight: 600; margin-right: var(--s1); }
.table-caption { margin: 0 0 var(--s3); }

table { border-collapse: collapse; width: 100%; font: 13px/1.45 var(--sans); font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: var(--s2) var(--s3) var(--s2) 0; vertical-align: top; }
th:first-child, td:first-child { padding-left: var(--s3); }
thead th { font-weight: 600; color: var(--heading); background: var(--chip); }
thead th:first-child { border-radius: 6px 0 0 6px; } thead th:last-child { border-radius: 0 6px 6px 0; }
tbody td { border-bottom: 1px solid var(--rule); }
table.ops td, td.nowrap { white-space: nowrap; }
td.mono { font: 12px/1.45 var(--mono); color: var(--muted); }

footer { margin-top: var(--s8); padding-top: var(--s5); font-size: 12.5px; line-height: 1.8; color: var(--muted); text-align: center; }
@page { size: A4; margin: 0; }
@media print {
  header { padding: 18mm 0 var(--s6); } main { max-width: none; padding: 0 14mm 14mm; }
  section { margin-top: var(--s5); padding-top: var(--s5); } h3 { margin-top: var(--s6); } h2, h3 { break-after: avoid; }
  .block, figure, table { break-inside: avoid; }
}
"""


def build_report(runs_dir: Path = RUNS_DIR, out_dir: Path = REPORT_DIR, registry_file: Path = REGISTRY_FILE) -> Path:
    runs = load_runs(runs_dir)
    current = same_data(current_runs(runs))
    registry = load_registry(registry_file)
    test_digests = {b['data']['examples_digest'] for b in registry['benchmarks'].values() if role(b) == 'test' and b['data']}
    if any(r['examples_digest'] in test_digests for r in runs):
        raise SystemExit('a run on the held-out test benchmark is in ml/runs: the development report never shows test results')
    styles = model_styles(runs)
    for c in registry['candidates']:
        LABELS[c['id']] = c['name']
        if c['model_id'] in styles:
            styles[c['id']] = styles[c['model_id']]  # a candidate keeps its recipe's colour and marker
    evaluation = with_candidates([r for r in current if r['kind'] == 'evaluation'], registry)
    results = eval_results(evaluation)
    reference = next((r['params']['reference_model'] for r in reversed(evaluation) if r['params'].get('reference_model') in styles), None)
    reference = reference or next(m for m in styles if m not in BASELINE_MODELS)
    by_kind = {r['kind']: r for r in current}

    parts, n_fig, n_tab, n_sec = [], 0, 0, 0

    def section(title: str) -> None:
        nonlocal n_sec
        n_sec += 1
        parts.append(('</section>' if n_sec > 1 else '') + f'<section><h2><span class="num">{n_sec}.</span>{title}</h2>')

    def figure(title: str, made: tuple[str, str] | None) -> None:
        nonlocal n_fig
        if made:
            n_fig += 1
            svg, caption = made
            parts.append(
                f'<div class="block"><h3>{title}</h3><figure>{svg}'
                f'<figcaption><span class="label">Figure {n_fig}.</span>{caption}</figcaption></figure></div>'
            )

    def table(title: str, html: str, caption: str) -> None:
        nonlocal n_tab
        n_tab += 1
        parts.append(
            f'<div class="block"><h3>{title}</h3><figure><figcaption class="table-caption">'
            f'<span class="label">Table {n_tab}.</span>{caption}</figcaption>{html}</figure></div>'
        )

    slices = evaluation[-1]['params'].get('slices', {}) if evaluation else {}
    section('Ranking quality')
    figure('Model comparison', fig_model_comparison(results, styles))
    figure('Change against the Text model', fig_gain(evaluation, styles))
    figure('Precision-recall curves', fig_curves(results, styles, 'pr'))
    figure('ROC curves', fig_curves(results, styles, 'roc'))
    section('Workload vs missed Send Supervisor leads')
    figure('Workload cleared', fig_workload(results, styles))
    table(
        'Operating points',
        table_operating_points(results, reference),
        f'Operating points of {escape(display_name(reference))} on the scored leads. Thresholds are chosen on these same leads, '
        'so the results are optimistic. The upper bound is a one-sided 95% Clopper-Pearson bound.',
    )
    figure('Confusion matrices', fig_confusion(results, reference))
    section('Calibration')
    figure('Reliability', fig_calibration(results, reference, styles))
    section('Data and inputs')
    if 'learning_curve' in by_kind:
        figure('Learning curve', fig_learning_curve(by_kind['learning_curve'], styles))
    if 'ablation' in by_kind:
        figure('Ablation', fig_ablation(by_kind['ablation']))
    section('Candidates, benchmarks and run history')
    table(
        'Benchmarks',
        table_benchmarks(registry),
        'Development benchmarks hold slices A and B and every result above. The held-out test benchmark is defined in advance '
        'and evaluated only once, on a frozen release candidate; this report never reads its data.',
    )
    if registry['candidates']:
        table(
            'Argus candidates',
            table_candidates(registry, runs),
            'Registered candidates of the Argus model family (<code>ml/registry.json</code>), with average precision and '
            '95% bootstrap intervals from each evidence run. Candidates are compared only on the same benchmark.',
        )
    figure('Average precision by run', fig_history(evaluation, styles))
    table(
        'Run records',
        table_runs(runs, current),
        'Every run record in <code>ml/runs</code>, newest first. Only schema 2 runs on the current data are plotted.',
    )
    parts.append('</section>')

    commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=REPO_ROOT, capture_output=True, text=True).stdout.strip()
    digest = current[0]['examples_digest']
    snapshot = current[0]['snapshot']
    n_examples = max((res['n'] for r in current for res in r['results'] if res['split'] == 'train'), default=0)
    benchmark = next((b for b, v in registry['benchmarks'].items() if v.get('examples_digest') == current[0]['examples_digest']), None)
    benchmark_line = f'<br>Development benchmark <code>{escape(benchmark)}</code>, slices A and B' if benchmark else ''
    candidate_lines = ''.join(
        f'<br>{escape(c["name"])}: the {escape(display_name(c["model_id"]))} model, {escape(c["recipe"])}'
        for c in registry['candidates']
        if c['id'] in styles
    )
    slice_lines = ''.join(f'<br>Slice {escape(k)}: {escape(v)}' for k, v in slices.items())
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Predicting Supervisor Escalation in Emergency Dispatch Leads</title><style>{CSS}</style></head>
<body><main>
<header>
<p class="kicker">{escape(registry['family']['name'])} · Experiment report</p>
<h1>Predicting Supervisor Escalation<br>in Emergency Dispatch Leads</h1>
<p class="subtitle">Each model scores a lead the moment the dispatcher first opens it, using only what was known then.</p>
<p class="meta">Snapshot <code>{escape(snapshot)}</code> · examples digest <code>{escape(digest)}</code>{benchmark_line}<br>Validation from {VALIDATION_START}{slice_lines}{candidate_lines}</p>
</header>
{''.join(parts)}
<footer>Generated {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')} from {len(runs)} run records at commit <code>{escape(commit)}</code>
by <code>uv run python -m leadml.report</code><br>The largest training set has {n_examples:,} leads.</footer>
</main></body></html>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / 'index.html'
    path.write_text(html, encoding='utf-8')
    return path


if __name__ == '__main__':
    print(build_report())
