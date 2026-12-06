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
from datetime import UTC, date, datetime, timedelta
from html import escape
from pathlib import Path

import matplotlib

matplotlib.use('svg')
logging.getLogger('matplotlib.font_manager').setLevel(logging.ERROR)  # missing fallback fonts are expected
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

from leadml.config import (  # noqa: E402
    REGISTRY_FILE,
    REPO_ROOT,
    REPORT_DIR,
    RUNS_DIR,
    SLICE_A_START,
    TEST_START,
    VALIDATION_START,
)
from leadml.pipeline_animation import ANIMATION_CSS, ANIMATION_HTML  # noqa: E402
from leadml.registry import load_registry, role  # noqa: E402

# Earthy hues on the dark surface: teal, ochre, sage, dusty rose, terracotta. Checked with the dataviz
# validate_palette.js (dark, surface #191919, all pairs): all >= 3:1 contrast and >= 15 normal-vision
# separation; colour-blind separation is in the 6-8 floor band, so every model also has its own marker.
PALETTE = ('#3FAFA9', '#BF9506', '#4B853E', '#B54481', '#D44F13')
MARKERS = ('o', 's', '^', 'D', 'v')
BASELINE_MODELS = {'always_noise'}  # drawn in grey: references, not candidates
BG, INK, MUTED, GRID, BASELINE_COLOR = '#191919', '#ECE7DE', '#9C968C', '#2F2C29', '#8C8882'
SEQUENTIAL = LinearSegmentedColormap.from_list('teal', ['#232120', PALETTE[0]])  # one hue, dark to bright
LABELS = {  # model_id -> plain name in figures and tables; build_report adds registry candidates (argus-0.1 -> Argus 0.1)
    'always_noise': 'Always junk',
    'text': 'Argus without context',
    'context_own': 'Argus without text',
    'context_all': "Argus without text, everyone's leads",
    'text+context_own': 'Argus (current)',
    'text+context_all': "Argus, everyone's leads",
    'text+context_received': 'Argus, leads relayed from the server',
}
CANDIDATE_RECIPES: dict[str, str] = {}  # candidate id -> recipe model_id, filled by build_report
RESEARCH_ONLY = ('context_all', 'context_received')  # inputs the dispatcher's browser cannot see: shown with a dagger, never as an option
DEPLOYABLE = 'text+context_own'  # the main story's model when its results exist
GROUP_LABELS = {
    'text': 'text',
    'lead_fields': 'lead fields',
    'source_novelty': 'source novelty',
    'county_cat_novelty': 'county + category novelty',
    'address': 'address numbers',
    'county_activity': 'county activity',
    'exact_repeat': 'exact repeats',
    'near_duplicate': 'near-duplicates',
    'all novelty': 'all novelty',
    'useful novelty': 'useful novelty',
}


def research_only(model_id: str) -> bool:
    base = CANDIDATE_RECIPES.get(model_id, model_id).partition(' + ')[0]
    return base.endswith(RESEARCH_ONLY)


def variant_name(model_id: str) -> str:
    """'text+context_all + address' -> "Text + both dispatchers' context + address numbers †"."""
    base, _, group = model_id.partition(' + ')
    name = LABELS.get(base, base) + (f' + {GROUP_LABELS.get(group, group)}' if group else '')
    return name + (' †' if research_only(base) else '')


def display_name(model_id: str) -> str:
    return LABELS.get(model_id, model_id) + (' †' if research_only(model_id) else '')


PERIOD_DATES = {'A': (SLICE_A_START, VALIDATION_START), 'B': (VALIDATION_START, TEST_START)}  # slice -> [start, end)


def period(slice_name: str) -> str:
    """'A' -> 'Check 1 (25–30 Nov)': the scored dates of a slice, for readers."""
    if slice_name not in PERIOD_DATES:
        return f'Slice {slice_name}'
    start, end = (date.fromisoformat(d) for d in PERIOD_DATES[slice_name])
    last = end - timedelta(days=1)
    return f'Check {list(PERIOD_DATES).index(slice_name) + 1} ({start.day}–{last.day} {last:%b})'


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
        if record.get('kind') in ('tuning', 'recipe_comparison', 'drift_check'):  # settings / recipe comparisons: not model colours
            continue
        for res in record.get('results', []):
            m = res['model_id']
            if m in styles or res.get('removed_group') or res.get('variant'):  # ablation / feature-group variants: own figures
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
    size = f' · {res["n"]:,} leads, {res["positives"]} important' if res else ''
    ax.set_title(f'({letter}) {period(slice_name).split(" (")[0]}{size}', loc='left', color=INK)  # dates are in the text


def _legend(fig: plt.Figure, models: list[str], styles: dict, extra: list[Line2D] = ()) -> None:
    handles = [Line2D([], [], color=styles[m][0], marker=styles[m][1], label=display_name(m)) for m in models] + list(extra)
    fig.legend(
        handles=handles, loc='lower center', bbox_to_anchor=(0.5, 1.0), ncol=min(len(handles), 6), columnspacing=1.2, handlelength=1.8
    )


def _pct(x: float) -> str:
    return f'{x:.0%}' if x >= 0.01 or x == 0 else f'{x:.1%}'


def _letters():
    return iter('abcdefghijklmnop')


def junk_cleared(op: dict) -> float:
    """Clear rate: the share of junk leads below the threshold, from the operating point's confusion counts."""
    c = op['confusion']
    return c['tn'] / max(1, c['tn'] + c['fp'])


def junk_curve(res: dict) -> tuple[list[float], list[float]]:
    """Workload curve as (% important missed, % junk cleared at most that many misses). Cleared leads include the
    missed ones, so junk cleared = round(share * n) - missed (the stored share has 4 decimals). The stored curve is
    sampled at 200 thresholds, so the exact operating points are added and the running maximum is taken."""
    n, pos, w = res['n'], res['positives'], res['curves']['workload']
    pts = [(k, max(0, round(share * n) - k)) for k, share in zip(w['missed'], w['leads_cleared_share'], strict=True)]
    pts += [(op['missed'], op['confusion']['tn']) for op in res['operating_points']]
    x, y, best = [], [], 0
    for k, tn in sorted(pts):
        best = max(best, tn)
        x.append(100 * k / pos)
        y.append(100 * best / (n - pos))
    return x, y


def at_limit(res: dict, recall: float = 0.95) -> dict | None:
    return next((op for op in res['operating_points'] if op['recall_target'] == recall), None)


# ---------- figures: each returns (svg, caption html) ----------


def fig_model_comparison(results: dict, styles: dict) -> tuple[str, str]:
    slices = sorted({s for _, s, _ in results})
    models = [m for m in styles if any((m, s, 'eval') in results for s in slices)]
    fig, axes = _panels(2, len(slices), height=0.28 * len(models) + 0.8, sharey=True)
    letters = _letters()
    for row, (metric, label, lo) in enumerate((('average_precision', 'Ranking score (AP)', 0), ('roc_auc', 'ROC-AUC', 0.4))):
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
            Line2D([], [], color=INK, marker='o', ls='', label='new leads (95% interval)'),
            Line2D([], [], color=INK, marker='o', mfc=BG, ls='', label='leads it learned from'),
            Line2D([], [], color=MUTED, ls=(0, (3, 2)), lw=0.8, label='chance'),
        ],
        loc='lower center', bbox_to_anchor=(0.5, 1.0), ncol=3,
    )  # fmt: skip
    fig.tight_layout()
    caption = (
        'Ranking score (AP) and ROC-AUC for every model. Filled markers are leads the model never saw; the bar is the 95% '
        'interval, the range the true value probably lies in. Hollow markers are the leads it learned from, which always '
        'look better. The dashed line is chance. † research only.'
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
        ax.set_xlabel(f'Change in ranking score (AP) vs {display_name(title_base)}')
        ax.set_title(f'({next(letters)}) {period(s)}', loc='left', color=INK)
    fig.tight_layout()
    caption = (
        f'How much each model ranks better than {escape(display_name(title_base))} on the same leads. An interval that '
        'crosses zero means no clear difference. † research only.'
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
            ax.set(
                xlabel='Recall (share of important leads caught)',
                ylabel='Precision (share of kept leads that are important)' if col == 0 else None,
            )
        else:
            ax.plot([0, 1], [0, 1], color=MUTED, ls=(0, (3, 2)), lw=0.8)
            ax.set(xlabel='Share of junk kept for review', ylabel='Share of important leads caught' if col == 0 else None)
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
            'Precision against recall on new leads; the ranking score (AP) is the area under each curve. The dashed line is '
            'chance, the share of important leads. † research only.'
        )
    else:
        caption = 'ROC curves on new leads; ROC-AUC is the area under each curve. The dashed diagonal is chance. † research only.'
    return _svg(fig), caption


def fig_junk_cleared(results: dict, model: str) -> tuple[str, str]:
    """The main chart: junk cleared against important leads missed for one model, with the 1-in-20 limit marked."""
    slices = sorted({s for m, s, sp in results if m == model and sp == 'eval'})
    fig, ax = plt.subplots(figsize=(WIDTH, 3.3))
    top = 100 * WORKLOAD_MAX_MISS_SHARE
    ax.axvspan(5, top, color=GRID, alpha=0.6, lw=0, zorder=0)
    ax.axvline(5, color=INK, lw=1.0, ls=(0, (3, 2)), zorder=1)
    ax.text(5.3, 97, 'limit: 1 in 20 important leads missed', color=INK, va='top', fontsize=8)
    ax.text(top - 0.3, 3, 'more misses than the limit allows', color=MUTED, ha='right', va='bottom', fontsize=8)
    for i, s in enumerate(slices):
        res = results[model, s, 'eval']
        x, y = junk_curve(res)
        ax.plot(x, y, color=PALETTE[i], drawstyle='steps-post', lw=1.8, label=period(s), zorder=3)
        if (op := at_limit(res)) is not None:
            px, py = 100 * op['missed'] / res['positives'], 100 * junk_cleared(op)
            ax.plot(px, py, 'o', color=PALETTE[i], mec=BG, mew=1.5, ms=8, zorder=4)
            ax.annotate(f'{py:.0f}%', (px, py), xytext=(-7, 0), textcoords='offset points', ha='right', va='center', color=INK)
    ax.set(xlim=(0, top), ylim=(0, 100), xlabel='Important leads missed (%)', ylabel='Junk leads cleared (%)')
    ax.legend(loc='lower right', bbox_to_anchor=(1.0, 0.1), frameon=False)
    fig.tight_layout()
    caption = (
        'Each line is one check period. Moving right, the cut-off rises: more junk is cleared, but more important leads '
        'are missed. Dots mark the most junk cleared while missing no more than 1 in 20 important leads. The cut-off was '
        'chosen on these same leads, so the curves are optimistic.'
    )
    return _svg(fig), caption


def fig_workload(results: dict, styles: dict) -> tuple[str, str]:
    slices = sorted({s for _, s, _ in results})
    fig, axes = _panels(2, len(slices), height=2.3, sharex='col', sharey=True)
    letters = _letters()
    rows = ('Junk leads cleared (%)', 'Junk handling time cleared (%)')
    for row, label in enumerate(rows):
        for col, s in enumerate(slices):
            any_eval = next(results[k] for k in results if k[1] == s and k[2] == 'eval')
            ax = axes[row][col]
            for m, (color, _) in styles.items():
                if (res := results.get((m, s, 'eval'))) is None:
                    continue
                if row == 0:
                    x, y = junk_curve(res)
                else:
                    w = res['curves']['workload']
                    x = [100 * k / res['positives'] for k in w['missed']]
                    y = [100 * v for v in w['noise_hours_cleared_share']]
                ax.plot(x, y, color=color, drawstyle='steps-post', lw=1.5, label=m)
            ax.axvline(5, color=MUTED, lw=0.8, ls=(0, (3, 2)))
            ax.set(xlim=(0, 100 * WORKLOAD_MAX_MISS_SHARE), ylim=(0, 100))
            ax.set_ylabel(label if col == 0 else None)
            if row == 1:
                ax.set_xlabel('Important leads missed (%)')
                ax.set_title(f'({next(letters)}) {period(s).split(" (")[0]}', loc='left', color=INK)
            else:
                _slice_title(ax, next(letters), s, any_eval)
    _legend(fig, [m for m in styles if any((m, s, 'eval') in results for s in slices)], styles)
    fig.tight_layout()
    caption = (
        'Figure 1 for every model: junk cleared (top) and time spent on junk cleared (bottom) against important leads missed. '
        'The dashed line is the 1-in-20 limit. † research only.'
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
            ax.set_yticks([0, 1], ['Important', 'Junk'] if col == 0 else ['', ''])
            ax.tick_params(length=0)
            ax.grid(False)
            for spine in ax.spines.values():
                spine.set_visible(False)
            ax.set_title(f'({next(letters)}) Check {"AB".find(s) + 1 or s}: keep ≥ {op["recall_target"]:.0%}', loc='left', color=INK)
    fig.tight_layout()
    caption = (
        f'What {escape(display_name(model))} would do at three cut-offs: keep all, 99% or 95% of important leads. Rows are '
        "the dispatcher's decision, columns the model's; each cell gives the count and its share of the row. An important lead in the "
        '"Clear" column is a false negative: an important lead classified as junk. Cut-offs are chosen on these same leads.'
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
        ax.set(xlim=(0, 1), ylim=(0, 1), xlabel='Model score', ylabel='Share actually important' if col == 0 else None)
        ax.set_aspect('equal')
        _slice_title(ax, next(letters), s, res)
    fig.tight_layout()
    n_bins = len(results[model, slices[0], 'eval']['curves']['calibration']['n'])
    caption = (
        f'Whether a score of 0.3 means a 30% chance of an important lead (calibration), for {escape(display_name(model))} in '
        f'{n_bins} groups of equal size with 95% intervals. Points on the dashed diagonal would mean the score reads as a '
        'probability. Argus uses the score only to order leads, so it does not need to be one.'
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
        ax.set(xticks=days_all, ylim=(0, 1.05), xlabel='Days of data learned from', ylabel='Ranking score (AP)' if col == 0 else None)
        ax.set_xlim(min(days_all) - 0.5, max(days_all) + 0.5)
        _slice_title(ax, next(letters), s, ev)
    _legend(
        fig, models, styles,
        [Line2D([], [], color=INK, label='new leads (band: 95% interval)'),
         Line2D([], [], color=INK, ls=(0, (3, 2)), marker='o', mfc=BG, label='leads it learned from')],
    )  # fmt: skip
    fig.tight_layout()
    caption = (
        'Ranking score as the model learns from more days, always tested on the same later leads, with 95% bands. Dashed '
        'lines are the leads it learned from. † research only.'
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
        ax.set_xlabel('Change in ranking score (AP)')
        full_res = next(r for r in record['results'] if r['slice'] == s and r.get('removed_group') is None)
        ax.set_title(
            f'({next(letters)}) {period(s).split(" (")[0]} · full model {full_res["average_precision"]:.3f}', loc='left', color=INK
        )
    fig.tight_layout()
    caption = (
        f'What each input contributes (ablation): the change in ranking score when one input group is removed from '
        f'{escape(display_name(full))} and the model is retrained, with 95% intervals. The biggest drop marks the input it relies on most.'
    )
    return _svg(fig), caption


def fig_feature_groups(record: dict) -> tuple[str, str]:
    base = record['params']['base_model']
    useful = record['params'].get('useful_groups', [])
    verdict = (
        f'Groups that helped in both periods: {escape(", ".join(GROUP_LABELS.get(g, g) for g in useful))}.'
        if useful
        else 'No group helped in both periods, so none was adopted.'
    )
    comps = [c for c in same_data([record])[0]['comparisons'] if c['base'] == base]
    slices = sorted({c['slice'] for c in comps})
    others = list(dict.fromkeys(c['other'] for c in comps))
    fig, axes = _panels(1, len(slices), height=0.3 * len(others) + 0.9, sharex=True, sharey=True)
    letters = _letters()
    for col, s in enumerate(slices):
        ax = axes[0][col]
        for y, other in enumerate(others):
            c = next(c for c in comps if c['slice'] == s and c['other'] == other)
            d, (lo, hi) = c['ap_diff'], c['ci95']
            ax.errorbar(d, y, xerr=[[d - lo], [hi - d]], fmt='o', color=INK, elinewidth=0.9, capsize=2)
        ax.axvline(0, color=MUTED, lw=0.8)
        ax.set_yticks(range(len(others)), [variant_name(o) for o in others])
        ax.set_ylim(len(others) - 0.5, -0.5)
        ax.grid(axis='y', visible=False)
        ax.set_xlabel('Change in ranking score (AP)')
        res = next(r for r in record['results'] if r['slice'] == s and r['model_id'] == base)
        ax.set_title(f'({next(letters)}) {period(s).split(" (")[0]} · base {res["average_precision"]:.3f}', loc='left', color=INK)
    fig.tight_layout()
    caption = (
        f'Experiment 006 (research only, built on the Argus 0.1 recipe, {escape(display_name(base))}): the change in ranking '
        "score when repeat-detection inputs are added, alone and together, and when the context is rebuilt from the dispatcher's own or "
        'server-relayed activity. ' + verdict
    )
    return _svg(fig), caption


def table_feature_groups(record: dict) -> str:
    comps = {(c['slice'], c['base'], c['other']): c for c in record['comparisons']}
    base = record['params']['base_model']

    def gain(c: dict | None) -> str:
        return f'{c["ap_diff"]:+.3f}<br><span class="ci">[{c["ci95"][0]:+.3f}, {c["ci95"][1]:+.3f}]</span>' if c else '—'

    def with_ci(r: dict, key: str) -> str:
        lo, hi = r[f'{key}_ci95']
        return f'{r[key]:.3f}<br><span class="ci">[{lo:.3f}, {hi:.3f}]</span>'

    rows = []
    for r in record['results']:
        s, m = r['slice'], r['model_id']
        own_base = m.split(' + ', 1)[0]  # v1 at the same visibility
        same_vis = comps.get((s, own_base, m)) if own_base != base else None
        ops = ''.join(f'<td>{_pct(junk_cleared(op))} ({op["missed"]})</td>' for op in r['operating_points'])
        rows.append(
            f'<tr><td>{"AB".find(s) + 1 or s}</td><td>{escape(variant_name(m))}</td><td>{with_ci(r, "average_precision")}</td>'
            f'<td>{gain(comps.get((s, base, m)))}</td><td>{gain(same_vis)}</td>'
            f'<td>{with_ci(r, "roc_auc")}</td>{ops}</tr>'
        )
    head = ''.join(f'<th>Junk cleared, {op["recall_target"]:.0%} kept (missed)</th>' for op in record['results'][0]['operating_points'])
    return (
        '<table class="compact"><thead><tr><th>Check</th><th>Model</th><th>AP</th><th>AP change vs Argus 0.1 recipe</th>'
        f'<th>AP change vs same context without new inputs</th><th>ROC-AUC</th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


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
        ax.set(ylim=(0, 1), ylabel='Ranking score (AP)' if col == 0 else None)
        ax.grid(axis='x', visible=False)
        ax.set_title(f'({next(letters)}) {period(s)}', loc='left', color=INK)
    _legend(fig, [m for m in models if any(res['model_id'] == m for r in records for res in r['results'])], styles)
    fig.tight_layout()
    caption = (
        'Ranking score on new leads in each evaluation run on the current data, by experiment number and date, with 95% '
        'intervals. Runs on other data are listed in the run records table only. † research only.'
    )
    return _svg(fig), caption


# ---------- tables ----------


def table_operating_points(results: dict, model: str) -> str:
    rows = []
    for s in sorted({s for m, s, sp in results if m == model and sp == 'eval'}):
        res = results[model, s, 'eval']
        for op in res['operating_points']:
            rows.append(
                f'<tr><td>{escape(period(s))}</td><td>{op["recall_target"]:.0%}</td><td>{op["missed"]} of {res["positives"]}</td>'
                f'<td>{op["miss_rate_upper_95"]:.1%}</td><td>{junk_cleared(op):.1%}</td><td>{op["leads_cleared_share"]:.1%}</td>'
                f'<td>{op["noise_hours_cleared"]:.1f} h ({op["noise_hours_cleared_share"]:.0%})</td></tr>'
            )
    return (
        '<table class="ops"><thead><tr><th>Check period</th><th>Important kept</th><th>Missed</th><th>Miss rate could be up to</th>'
        '<th>Junk cleared</th><th>All leads cleared</th><th>Junk handling time cleared</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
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
            f'<tr><td>{escape(display_name(c["id"]))}</td><td>{escape(c["recipe"])}</td><td class="mono">{escape(c["benchmark"])}</td>'
            f'<td class="mono">{escape(c["evidence_run"][:-5])}</td>{cells}</tr>'
        )
    return (
        '<table><thead><tr><th>Candidate</th><th>Recipe</th><th>Benchmark</th><th>Evidence run</th>'
        f'<th>AP, {period("A")}</th><th>AP, {period("B")}</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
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

ICONS = {  # Lucide icon paths (ISC licence), inline so the page stays a single offline file
    'file-text': '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>'
    '<path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    'activity': '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    'sort': '<path d="m3 16 4 4 4-4"/><path d="M7 20V4"/><path d="M11 4h4"/><path d="M11 8h7"/><path d="M11 12h10"/>',
    'inbox': '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 '
    '2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
    'alert': '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    'trash': '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    'gauge': '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>',
    'check': '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><path d="m9 11 3 3L22 4"/>',
    'clock': '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    'target': '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
    'users': '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/>'
    '<path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    'database': '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/>',
    'lock': '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    'arrow': '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
    'info': '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    'flask': '<path d="M10 2v7.527a2 2 0 0 1-.211.896L4.72 20.55a1 1 0 0 0 .9 1.45h12.76a1 1 0 0 0 .9-1.45l-5.069-10.127A2 2 0 0 1 '
    '14 9.527V2"/><path d="M8.5 2h7"/><path d="M14.5 16h-5"/>',
}


def icon(name: str) -> str:
    return (
        '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>'
    )


def card(icon_name: str, title: str, body: str, kind: str = '') -> str:
    return f'<div class="card {kind}">{icon(icon_name)}<div><h4>{title}</h4><p>{body}</p></div></div>'


def stat(label: str, value: str, note: str) -> str:
    return f'<div class="card stat"><div class="label">{label}</div><div class="value">{value}</div><div class="note">{note}</div></div>'


def cards(*items: str, cls: str = '') -> str:
    return f'<div class="cards {cls}">{"".join(items)}</div>'


CSS = """
:root {
  color-scheme: dark; -webkit-print-color-adjust: exact; print-color-adjust: exact;
  --bg: #191919; --heading: #EDE9E2; --body: #C2BCB3; --muted: #8F8981; --rule: rgba(255, 255, 255, 0.08);
  --chip: rgba(255, 255, 255, 0.075); --card: rgba(255, 255, 255, 0.035); --card-line: rgba(255, 255, 255, 0.09);
  --link: #7FB0E6; --accent: #D97757; --caution: #C9A24A;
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
p { margin: 0 0 var(--s3); }
b, dfn { color: var(--heading); font-weight: 600; font-style: normal; }

header { text-align: center; padding: var(--s8) 0 var(--s6); }
.kicker { font-size: 12.5px; letter-spacing: 0.04em; color: var(--muted); margin: 0 0 var(--s3); }
h1 { font: 600 34px/1.2 var(--serif); color: var(--heading); margin: 0 0 var(--s3); letter-spacing: -0.01em; }
.subtitle { font-size: 16.5px; color: var(--body); margin: 0 auto var(--s4); max-width: 560px; }
.meta { font-size: 13px; color: var(--muted); margin: 0 auto; }

section { margin-top: var(--s6); padding-top: var(--s6); border-top: 1px solid rgba(255, 255, 255, 0.12); }
h2 { font: 600 22px/1.25 var(--serif); color: var(--heading); margin: 0 0 var(--s4); }
h2 .num { font: 600 0.9em/1 var(--sans); color: var(--heading); margin-right: 0.5em; font-variant-numeric: lining-nums tabular-nums; }
h3 { font: 600 16.5px/1.3 var(--serif); color: var(--heading); margin: var(--s6) 0 var(--s3); }
h2 + .block h3, .intro + .block h3 { margin-top: 0; }
.lead { font-size: 16.5px; line-height: 1.6; color: var(--heading); }

.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: var(--s3); margin: var(--s4) 0; }
.cards.two { grid-template-columns: repeat(2, 1fr); }
.card { display: flex; gap: var(--s3); align-items: flex-start; background: var(--card); border: 1px solid var(--card-line);
  border-radius: 12px; padding: var(--s3) var(--s4) var(--s3) var(--s3); break-inside: avoid; }
.card .icon { flex: none; width: 20px; height: 20px; margin-top: 2px; color: var(--accent); }
.card.caution .icon { color: var(--caution); }
.card.quiet .icon { color: var(--muted); }
.card h4 { font: 600 14px/1.4 var(--sans); color: var(--heading); margin: 0 0 var(--s1); }
.card p { font-size: 13.5px; line-height: 1.55; margin: 0; }
.card.stat { display: block; padding: var(--s3) var(--s4); }
.stat .label { font-size: 12.5px; color: var(--muted); margin-bottom: var(--s1); }
.stat .value { font: 600 32px/1.15 var(--sans); color: var(--heading); font-variant-numeric: tabular-nums; }
.stat .note { font-size: 13px; line-height: 1.55; color: var(--body); margin-top: var(--s2); }
.stat .note .muted { color: var(--muted); }
.defs { display: grid; gap: var(--s2); margin: 0 0 var(--s3); font-size: 14px; }
.defs dfn { margin-right: var(--s1); }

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
table.compact { font-size: 11.5px; } table.compact td:nth-child(2) { min-width: 120px; } table.compact th, table.compact td { padding-right: 8px; } .ci { color: var(--muted); white-space: nowrap; }
td.mono { font: 12px/1.45 var(--mono); color: var(--muted); }

.appendix-head { margin-top: var(--s8); text-align: center; }
.appendix-head h2 { margin-bottom: var(--s3); }
footer { margin-top: var(--s8); padding-top: var(--s5); font-size: 12.5px; line-height: 1.8; color: var(--muted); text-align: center; }
@page { size: A4; margin: 0; }
@media print {
  header { padding: 18mm 0 var(--s6); } main { max-width: none; padding: 0 14mm 14mm; }
  section { margin-top: var(--s5); padding-top: var(--s5); } h3 { margin-top: var(--s6); } h2, h3 { break-after: avoid; }
  .block, figure, table, .card, .cards { break-inside: avoid; } .block.long, .block.long figure, .block.long table { break-inside: auto; }
  tr { break-inside: avoid; } .appendix-head { break-before: page; margin-top: 0; padding-top: 18mm; }
  footer { margin-top: var(--s3); padding-top: 0; font-size: 10.5px; line-height: 1.5; } main { padding-bottom: 6mm; }
}
@media screen and (max-width: 640px) {
  main { padding: 0 var(--s3) var(--s7); } header { padding: var(--s7) 0 var(--s5); } h1 { font-size: 27px; }
  .cards.two { grid-template-columns: 1fr; } figure { overflow-x: auto; } table { min-width: 560px; }
}
"""


def _interval(lo: float, hi: float) -> str:
    return f'{lo:.2f}–{hi:.2f}'


def build_report(runs_dir: Path = RUNS_DIR, out_dir: Path = REPORT_DIR, registry_file: Path = REGISTRY_FILE) -> Path:
    runs = load_runs(runs_dir)
    current = same_data(current_runs(runs))
    registry = load_registry(registry_file)
    test_digests = {b['data']['examples_digest'] for b in registry['benchmarks'].values() if role(b) == 'test' and b['data']}
    if any(r['examples_digest'] in test_digests for r in runs):
        raise SystemExit('a run on the held-out test benchmark is in ml/runs: the development report never shows test results')
    styles = model_styles(runs)
    for c in registry['candidates']:
        LABELS[c['id']] = c['name'] + (", uses the other dispatcher's data" if research_only(c['model_id']) else '')
        CANDIDATE_RECIPES[c['id']] = c['model_id']
        if c['model_id'] in styles:
            styles[c['id']] = styles[c['model_id']]  # a candidate keeps its recipe's colour and marker
    evaluation = with_candidates([r for r in current if r['kind'] == 'evaluation'], registry)
    results = eval_results(evaluation)
    reference = next((r['params']['reference_model'] for r in reversed(evaluation) if r['params'].get('reference_model') in styles), None)
    reference = reference or next(m for m in styles if m not in BASELINE_MODELS)
    main_model = DEPLOYABLE if any(k[0] == DEPLOYABLE and k[2] == 'eval' for k in results) else reference
    slices = sorted({s for m, s, sp in results if m == main_model and sp == 'eval'})
    main = {s: results[main_model, s, 'eval'] for s in slices}
    name = escape(display_name(main_model))
    by_kind = {r['kind']: r for r in current}
    n_all, p_all = sum(r['n'] for r in main.values()), sum(r['positives'] for r in main.values())
    test = next((b for b in registry['benchmarks'].values() if role(b) == 'test' and b['status'] == 'defined'), None)

    parts, n_fig, n_tab, is_open = [], 0, 0, False

    def section(num: str | None, title: str = '') -> None:
        """Close the open section; open a new one unless num is None."""
        nonlocal is_open
        parts.append('</section>' if is_open else '')
        is_open = num is not None
        if is_open:
            parts.append(f'<section><h2><span class="num">{num}</span>{title}</h2>')

    def figure(title: str | None, made: tuple[str, str] | None) -> None:
        nonlocal n_fig
        if made:
            n_fig += 1
            svg, caption = made
            head = f'<h3>{title}</h3>' if title else ''
            parts.append(
                f'<div class="block">{head}<figure>{svg}'
                f'<figcaption><span class="label">Figure {n_fig}.</span>{caption}</figcaption></figure></div>'
            )

    def table(title: str, html: str, caption: str, long: bool = False) -> None:
        nonlocal n_tab
        n_tab += 1
        parts.append(
            f'<div class="block{" long" if long else ""}"><h3>{title}</h3><figure><figcaption class="table-caption">'
            f'<span class="label">Table {n_tab}.</span>{caption}</figcaption>{html}</figure></div>'
        )

    # 1. The problem
    section('1', 'The problem')
    share = p_all / max(1, n_all)
    parts.append(
        '<p class="lead">A fire dispatcher reviews every incoming lead and ends it one of three ways: send it to a supervisor, '
        'mark it a duplicate, or mark it do-not-send. Only the first needs attention. The other two are junk, and Argus '
        'treats them as one.</p>'
        + cards(
            stat('Leads checked', f'{n_all:,}', f'in {len(slices)} check periods'),
            stat('Important', f'{p_all:,}', f'{share:.1%} of leads, about 1 in {round(1 / share) if share else 0}'),
            stat('Junk', f'{n_all - p_all:,}', f'{1 - share:.1%}: duplicates and do-not-send'),
        )
        + f'<p>A model that called every lead junk would be right {1 - share:.0%} of the time and miss every important lead. '
        'So this report never relies on overall accuracy. It asks two things: how many important leads are missed, and '
        'how much junk is cleared.</p>'
    )

    # 2. How Argus helps
    section('2', 'How Argus helps')
    parts.append(
        '<p class="lead">Argus scores each lead the moment the dispatcher first opens it, using only what was known then.</p>'
        + cards(
            card('file-text', 'Reads the lead', 'The transcript and fields shown on the lead screen.'),
            card('activity', 'Checks recent activity', 'Whether a similar lead, from the same source or the same county and '
                 'category, came in shortly before, as seen in the dispatcher\'s own browser.'),
            card('sort', 'Labels, never hides', 'A lead that looks like spam gets a "likely spam" label on its heading. Nothing is reordered or hidden.'),
        )
        + '<p>Two versions are compared. <b>Argus without context</b> reads the lead text only. <b>Argus (current)</b> reads the text and relevant '
        'recent activity. Both use only information the dispatcher\'s browser can access.</p>'
    )  # fmt: skip
    figure(
        'How Argus scores one lead',
        (
            ANIMATION_HTML,
            'One lead from text to label. The weights and leads are invented for illustration. The real model learns its '
            'weights from past dispositions, one per word or word pair and one per context item.',
        ),
    )

    # 3. How well it ranks
    section('3', 'How well it ranks leads')
    chance = share
    stats = []
    for s, r in main.items():
        (alo, ahi), (rlo, rhi) = r['average_precision_ci95'], r['roc_auc_ci95']
        text = results.get(('text', s, 'eval')) if main_model != 'text' else None
        compare = f'Text alone {text["average_precision"]:.2f} · ' if text else ''
        stats.append(
            stat(
                escape(period(s)), f'{r["average_precision"]:.2f}',
                f'ranking score, likely between {_interval(alo, ahi)}<br>ROC-AUC {r["roc_auc"]:.2f} '
                f'<span class="muted">({_interval(rlo, rhi)})</span><br><span class="muted">{compare}guessing '
                f'{r["positives"] / r["n"]:.2f} · {r["n"]:,} leads, {r["positives"]} important</span>',
            )
        )  # fmt: skip
    parts.append(
        f'<p class="lead">{name} is the best model the dispatcher\'s browser can run. Both measures below come from leads it never saw '
        'while learning.</p><div class="defs">'
        f'<div><dfn>Ranking score (AP)</dfn>how well the model ranks important leads above junk. 1.0 is perfect; guessing '
        f'scores about {chance:.2f}.</div>'
        '<div><dfn>ROC-AUC</dfn>how often an important lead is ranked above a junk lead. 0.5 is a coin flip.</div></div>'
        + cards(*stats, cls='two')
    )
    notes = []
    if 'feature_groups' in by_kind:
        useful = by_kind['feature_groups']['params'].get('useful_groups', [])
        notes.append(
            'Adding repeat-detection inputs did not improve the ranking in both check periods, so none was adopted.'
            if not useful
            else f'Repeat-detection inputs helped in both periods ({escape(", ".join(useful))}) but are not adopted yet.'
        )
    notes += [
        escape(c['name']) + ", the registered candidate, also uses the other dispatcher's activity, which the dispatcher's browser cannot "
        'see, so it stays a research result.'
        for c in registry['candidates']
        if research_only(c['id']) and any((c['id'], s, 'eval') in results for s in slices)
    ]
    if notes:
        parts.append(card('info', 'Earlier experiments', ' '.join(notes) + ' Details in the appendix.', 'quiet'))

    # 4. How much junk it can clear
    section('4', 'How much junk it can clear')
    parts.append(
        '<p class="lead">If leads below a cut-off score were moved down the list, how much junk would go, and how many '
        'important leads would go with it?</p><div class="defs">'
        '<div><dfn>Clear rate</dfn>the share of junk leads that could be safely deprioritised at a given miss rate.</div>'
        '<div><dfn>Recall</dfn>the share of important leads caught.</div>'
        '<div><dfn>False negative</dfn>an important lead classified as junk: a miss.</div></div>'
        '<p>The limit used here is a recall of 95%: no more than 1 in 20 important leads missed.</p>'
    )
    figure(None, fig_junk_cleared(results, main_model))
    limit_stats = []
    for s, r in main.items():
        if (op := at_limit(r)) is not None:
            limit_stats.append(
                stat(
                    escape(period(s)), f'{junk_cleared(op):.0%}',
                    f'of junk cleared<br>{op["missed"]} of {r["positives"]} important leads missed '
                    f'({op["missed"] / r["positives"]:.1%})<br><span class="muted">true miss rate could be up to '
                    f'{op["miss_rate_upper_95"]:.1%}</span>',
                )
            )  # fmt: skip
    parts.append(
        cards(*limit_stats, cls='two')
        + card('alert', 'Measured, not guaranteed', 'These are results on past leads, with the cut-off chosen on those same '
               'leads. On new leads expect somewhat less junk cleared or more misses. "Could be up to" is the highest miss '
               'rate consistent with what was measured, at 95% confidence.', 'caution')
    )  # fmt: skip

    # 5. Limitations
    section('5', 'Limitations')
    p_min = min((r['positives'] for r in main.values()), default=0)
    limits = [
        card('clock', 'Past leads only', f'Every number comes from {n_all:,} past leads. Nothing has run live yet.', 'caution'),
        card('target', 'Optimistic cut-offs', 'The cut-off is chosen on the same leads it is measured on, so new leads will '
             'do somewhat worse.', 'caution'),
        card('users', 'Few important leads', f'A check period holds as few as {p_min} important leads, so a single lead moves '
             f'the miss rate by {100 / max(1, p_min):.1f} points and the ranges are wide.', 'caution'),
    ]  # fmt: skip
    if main_model == DEPLOYABLE:
        limits.append(
            card('database', 'Activity is not stored yet', 'The dispatcher\'s browser sees the recent activity the model needs but does not '
                 'keep it. A local 24-hour store has to be built before Argus (current) can run live.', 'caution')
        )  # fmt: skip
    if test:
        w = test['definition']['window_utc']
        last = date.fromisoformat(w['end_exclusive'][:10]) - timedelta(days=1)
        export = date.fromisoformat(test['definition']['export_not_before'][:10])
        limits.append(
            card('lock', 'Final test still to come', f'Leads first opened {date.fromisoformat(w["start"][:10]).day}–{last.day} '
                 f'{last:%b} are held back. A frozen model is tested on them once, after the data export on '
                 f'{export.day} {export:%b}. No result here uses them.', 'caution')
        )  # fmt: skip
    parts.append(cards(*limits, cls='two'))

    # 6. Next step
    section('6', 'Next step')
    parts.append(
        card('arrow', 'Make Argus (current) ready to run', 'Decide which model to carry forward as the next candidate, build the '
             "local activity store in the extension, then freeze the model and test it once on the held-back leads. Its first "
             'use will be a "likely spam" label on the lead heading, never reordering or hiding.')
    )  # fmt: skip
    section(None)

    # Appendix
    parts.append(
        '<div class="appendix-head"><p class="kicker">Appendix</p><h2>Details and earlier experiments</h2></div>'
        + card('flask', '† Research only', "Models marked † use the other dispatcher's activity, which the dispatcher's browser cannot see. "
               'They are kept to explain earlier experiments, including Argus 0.1, and are not deployment options.', 'quiet')
    )  # fmt: skip
    section('A', 'All models compared')
    figure('Ranking quality', fig_model_comparison(results, styles))
    figure('Change against the Text model', fig_gain(evaluation, styles))
    figure('Precision and recall', fig_curves(results, styles, 'pr'))
    figure('ROC curves', fig_curves(results, styles, 'roc'))
    section('B', 'Clearing junk in detail')
    figure('Every model', fig_workload(results, styles))
    table(
        f'{name} at three cut-offs',
        table_operating_points(results, main_model),
        'Junk cleared is the clear rate; all leads cleared also counts the important leads moved down. "Miss rate could be up '
        'to" is a one-sided 95% upper bound (Clopper-Pearson). Cut-offs are chosen on these same leads, so the results are '
        'optimistic.',
    )
    figure('Decisions at each cut-off', fig_confusion(results, main_model))
    section('C', 'Calibration')
    figure('Score against outcome', fig_calibration(results, main_model, styles))
    section('D', 'Data and inputs')
    if 'learning_curve' in by_kind:
        figure('How much data it needs', fig_learning_curve(by_kind['learning_curve'], styles))
    if 'ablation' in by_kind:
        figure('What each input contributes', fig_ablation(by_kind['ablation']))
    if 'feature_groups' in by_kind:
        fg = by_kind['feature_groups']
        figure('Repeat-detection inputs (experiment 006)', fig_feature_groups(fg))
        n = {r['slice']: (r['n'], r['positives']) for r in fg['results']}
        table(
            'Experiment 006: every variant',
            table_feature_groups(fg),
            'Every variant of experiment 006 ('
            + '; '.join(f'{escape(period(s))}: {a:,} leads, {p} important' for s, (a, p) in sorted(n.items()))
            + '). Junk cleared at each target comes with the important leads missed there. AP and ROC-AUC carry 95% '
            'intervals. Cut-offs are chosen on these same leads, so the shares are optimistic; at 100% kept a single lead '
            'can move them. † research only.',
            long=True,
        )
    section('E', 'Registry and run history')
    table(
        'Benchmarks',
        table_benchmarks(registry),
        'The development benchmark holds both check periods and every result in this report. The held-out test benchmark '
        'is defined in advance and evaluated once, on a frozen release candidate; this report never reads its data.',
    )
    if registry['candidates']:
        table(
            'Argus candidates',
            table_candidates(registry, runs),
            'Registered candidates (<code>ml/registry.json</code>) with their ranking score and 95% interval from the evidence '
            'run. Candidates are compared only on the same benchmark. † research only.',
        )
    figure('Ranking score by run', fig_history(evaluation, styles))
    table(
        'Run records',
        table_runs(runs, current),
        'Every run record in <code>ml/runs</code>, newest first. Only schema 2 runs on the current data are plotted.',
        long=True,
    )
    section(None)

    commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=REPO_ROOT, capture_output=True, text=True).stdout.strip()
    digest = current[0]['examples_digest']
    snapshot = current[0]['snapshot']
    n_examples = max((res['n'] for r in current for res in r['results'] if res['split'] == 'train'), default=0)
    benchmark = next((b for b, v in registry['benchmarks'].items() if v.get('examples_digest') == digest), None)
    benchmark_line = f' · benchmark <code>{escape(benchmark)}</code>' if benchmark else ''
    checks = ' and '.join(escape(period(s)) for s in slices)
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Argus: sorting important leads from junk</title><style>{CSS}{ANIMATION_CSS}</style></head>
<body><main>
<header>
<p class="kicker">{escape(registry['family']['name'])} · Progress report</p>
<h1>Sorting important leads<br>from junk</h1>
<p class="subtitle">A model that helps a fire dispatcher see first the leads that need a supervisor, and label the junk.</p>
<p class="meta">Measured on {n_all:,} past leads: {checks}</p>
</header>
{''.join(parts)}
<footer>Snapshot <code>{escape(snapshot)}</code> · examples digest <code>{escape(digest)}</code>{benchmark_line}<br>
Generated {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')} from {len(runs)} run records at commit <code>{escape(commit)}</code>
by <code>uv run python -m leadml.report</code><br>The largest training set has {n_examples:,} leads.</footer>
</main></body></html>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / 'index.html'
    path.write_text(html, encoding='utf-8')
    return path


if __name__ == '__main__':
    print(build_report())
