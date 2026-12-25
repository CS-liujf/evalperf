"""Rich terminal renderers for ``evalscope.perf.analysis`` payloads.

Designed for interactive human viewing on TTY terminals while keeping the
analysis kernel completely decoupled from ``rich`` (all ``rich`` imports are
deferred so minimal or non-TTY environments can continue using pure Markdown /
JSON without any extra dependency overhead).
"""

from __future__ import annotations

import importlib.util
import json
import os
from typing import Any, Dict, List, Optional, Sequence

from .formatter import _fmt, _fmt_pct_delta, _fmt_signed


def is_rich_available() -> bool:
    """Return True when ``rich`` can be imported in the current Python env."""
    return importlib.util.find_spec('rich') is not None


def _require_rich():
    try:
        from rich import box
        from rich.console import Console, Group
        from rich.panel import Panel
        from rich.rule import Rule
        from rich.syntax import Syntax
        from rich.table import Table
        from rich.text import Text
    except ImportError as exc:
        raise RuntimeError(
            'Rich terminal rendering requires the "rich" package. '
            'Install it with `pip install rich` or pass `--format md` / `--format json`.'
        ) from exc
    return {
        'box': box,
        'Console': Console,
        'Group': Group,
        'Panel': Panel,
        'Rule': Rule,
        'Syntax': Syntax,
        'Table': Table,
        'Text': Text,
    }


def _get_console(console: Any = None, force_terminal: bool = False):
    r = _require_rich()
    if console is not None:
        return console, r
    if force_terminal:
        dumb = os.environ.get('TERM', '').strip().lower() == 'dumb'
        kwargs: Dict[str, Any] = {'force_terminal': True, 'soft_wrap': False}
        if dumb:
            kwargs['color_system'] = 'standard'
        return r['Console'](**kwargs), r
    return r['Console'](), r


def _text(r: Dict[str, Any], value: Any, style: str = '') -> Any:
    return r['Text'](str(value), style=style)


def _success_rate_text(r: Dict[str, Any], rate: Any) -> Any:
    if rate is None:
        return _text(r, '—', 'dim')
    try:
        val = float(rate)
    except (TypeError, ValueError):
        return _text(r, f'{rate}%')
    style = 'green' if val >= 99.9 else ('yellow' if val >= 95.0 else 'bold red')
    return _text(r, f'{rate}%', style)


def _pct_score_text(r: Dict[str, Any], val: Any, high: float = 85.0, mid: float = 60.0) -> Any:
    if val is None:
        return _text(r, '—', 'dim')
    try:
        num = float(val)
    except (TypeError, ValueError):
        return _text(r, f'{val}%')
    style = 'green' if num >= high else ('yellow' if num >= mid else 'red')
    return _text(r, f'{val}%', style)


def _sample_tier_text(r: Dict[str, Any], tier: Optional[str]) -> Any:
    if tier == 'ok':
        return _text(r, 'ok', 'green')
    if tier == 'warn':
        return _text(r, 'warn', 'yellow')
    if tier == 'critical':
        return _text(r, 'critical (low-n)', 'bold red')
    return _text(r, tier or '—', 'dim')


def _verdict_style(verdict: Optional[str], pct_delta: Optional[float] = None, de_emphasized: bool = False) -> str:
    if de_emphasized or verdict not in ('improvement', 'regression'):
        return 'dim'
    strong = pct_delta is not None and abs(pct_delta) >= 3.0
    if verdict == 'improvement':
        return 'bold green' if strong else 'green'
    return 'bold red' if strong else 'red'


def _make_table(
    r: Dict[str, Any],
    title: Optional[str] = None,
    show_lines: bool = False,
    compact: bool = False,
    expand: bool = False,
) -> Any:
    return r['Table'](
        title=_text(r, title, 'bold') if title else None,
        title_justify='left',
        box=r['box'].ROUNDED,
        header_style='bold cyan',
        border_style='bright_black',
        show_lines=show_lines,
        pad_edge=not compact,
        padding=(0, 1) if not compact else (0, 0),
        expand=expand,
    )


def _kv_grid(r: Dict[str, Any], pairs: Sequence[tuple]) -> Any:
    grid = r['Table'].grid(padding=(0, 2, 0, 0))
    grid.add_column(style='bold dim', no_wrap=True)
    grid.add_column(overflow='fold')
    for key, val in pairs:
        if val is None or val == '':
            continue
        if isinstance(val, r['Text']):
            grid.add_row(f'{key}:', val)
        else:
            grid.add_row(f'{key}:', _text(r, val))
    return grid


def _print_drilldown_hint(console: Any, r: Dict[str, Any], label: str, cmd: str) -> None:
    line = r['Text']()
    line.append(f'{label}: ', style='dim italic')
    line.append(cmd, style='cyan')
    console.print(line)


def _format_created_compact(created_at: Optional[str]) -> str:
    if not created_at:
        return '—'
    parts = str(created_at).strip().split(' ')
    if len(parts) == 2:
        return f'{parts[0]}\n{parts[1]}'
    return str(created_at)


# ---------------------------------------------------------------------------
# 1. list
# ---------------------------------------------------------------------------


def render_report_list_rich(data: Dict[str, Any], console: Any = None, force_terminal: bool = False) -> None:
    con, r = _get_console(console, force_terminal=force_terminal)
    Text = r['Text']

    header = Text()
    header.append('Performance Reports', style='bold cyan')
    header.append('  ')
    header.append(str(data['root']), style='dim')
    header.append(f'\nShowing {len(data["reports"])} of {data["matched"]} matched ({data["total"]} total).', style='dim')
    con.print(r['Panel'](header, box=r['box'].ROUNDED, border_style='cyan'))

    reports = data.get('reports') or []
    if not reports:
        con.print(Text('No matching performance reports found.', style='dim italic'))
        return

    table = _make_table(r, show_lines=True, expand=True)
    table.add_column('Ref', style='bold cyan', no_wrap=True)
    table.add_column('Report', min_width=24, ratio=3, overflow='fold')
    table.add_column('Par', justify='right', no_wrap=True)
    table.add_column('Reqs', justify='right', no_wrap=True)
    table.add_column('OK', justify='right', no_wrap=True)
    table.add_column('RPS', justify='right', no_wrap=True)
    table.add_column('Lat', justify='right', no_wrap=True)
    table.add_column('Created', style='dim', no_wrap=True)

    for item in reports:
        conc = ','.join(str(c) for c in (item.get('concurrency') or [])) or '—'
        title = item.get('alias') or item.get('model') or '—'
        dataset = item.get('dataset') or '—'
        desc = (item.get('description') or '').strip().replace('\n', ' / ')
        if len(desc) > 72:
            desc = desc[:69] + '...'

        report_cell = Text()
        report_cell.append(str(title), style='bold')
        report_cell.append('\n')
        report_cell.append(str(item['path']), style='dim')
        report_cell.append('  ·  ', style='dim')
        report_cell.append(str(dataset), style='magenta')
        if desc:
            report_cell.append('\n')
            report_cell.append(desc, style='italic dim')

        best_lat = item.get('best_latency')
        lat_txt = f'{round(best_lat, 2)}s' if isinstance(best_lat, (int, float)) else (f'{best_lat}s' if best_lat is not None else '—')
        best_rps = item.get('best_rps')
        rps_txt = str(round(best_rps, 3)) if isinstance(best_rps, (int, float)) else _fmt(best_rps)
        table.add_row(
            _text(r, item['ref'], 'bold cyan'),
            report_cell,
            conc,
            str(item.get('total_requests', 0)),
            _success_rate_text(r, item.get('success_rate')),
            rps_txt,
            lat_txt,
            _format_created_compact(item.get('created_at')),
        )

    con.print(table)
    _print_drilldown_hint(con, r, 'Inspect latest', f'evalperf analyze report latest --outputs "{data["root"]}"')


# ---------------------------------------------------------------------------
# 2. report
# ---------------------------------------------------------------------------


def _render_findings_panel(con: Any, r: Dict[str, Any], findings: Sequence[Dict[str, Any]]) -> None:
    Text = r['Text']
    if not findings:
        con.print(
            r['Panel'](
                Text('No automated anomalies triggered.', style='green'),
                title=_text(r, 'Automated Findings', 'bold'),
                title_align='left',
                box=r['box'].ROUNDED,
                border_style='green',
            )
        )
        return

    severities = {f.get('severity') for f in findings}
    border = 'red' if 'critical' in severities else ('yellow' if 'warn' in severities else 'cyan')
    badge_styles = {
        'critical': ('[CRITICAL]', 'bold red'),
        'warn': ('[WARN]', 'bold yellow'),
        'info': ('[INFO]', 'bold cyan'),
    }
    lines = []
    for f in findings:
        badge, style = badge_styles.get(f.get('severity') or 'info', ('[INFO]', 'bold cyan'))
        line = Text()
        line.append(badge, style=style)
        line.append(' ')
        line.append(str(f.get('run') or ''), style='cyan')
        line.append(' · ', style='dim')
        line.append(str(f.get('category') or ''), style='magenta')
        line.append('  ')
        line.append(str(f.get('message') or ''))
        lines.append(line)

    con.print(
        r['Panel'](
            r['Group'](*lines),
            title=_text(r, f'Automated Findings ({len(findings)})', 'bold'),
            title_align='left',
            box=r['box'].ROUNDED,
            border_style=border,
        )
    )


def render_diagnosis_rich(data: Dict[str, Any], console: Any = None, force_terminal: bool = False) -> None:
    con, r = _get_console(console, force_terminal=force_terminal)
    Text = r['Text']
    rep = data['report']
    title = rep.get('alias') or rep.get('model') or rep['path']

    meta_pairs: List[tuple] = [
        ('Path', f'{rep["path"]}  ({rep["abs_path"]})'),
        ('Model', f'{rep.get("model") or "—"}   |   Dataset: {rep.get("dataset") or "—"}   |   API: {rep.get("api_type") or "—"}'),
        ('Endpoint', rep.get('endpoint') or '—'),
        ('Created', f'{rep.get("created_at") or "—"}   |   Runs: {rep.get("num_runs")}   |   Total Requests: {rep.get("total_requests")}'),
    ]
    if rep.get('dataset_path'):
        meta_pairs.append(('Dataset Path', rep['dataset_path']))
    if rep.get('description'):
        meta_pairs.append(('Description', rep['description'].replace('\n', ' / ')))
    cfg = rep.get('configuration') or {}
    cfg_items = [f'{k}={v}' for k, v in cfg.items() if k not in ('api', 'dataset', 'dataset_path') and str(v).strip()]
    if cfg_items:
        meta_pairs.append(('Config', ', '.join(cfg_items)))

    con.print(
        r['Panel'](
            _kv_grid(r, meta_pairs),
            title=_text(r, f'Performance Diagnosis: {title}', 'bold'),
            title_align='left',
            box=r['box'].ROUNDED,
            border_style='cyan',
        )
    )

    _render_findings_panel(con, r, data.get('findings') or [])

    # Run Overview
    ov = data.get('overview') or {}
    ov_cols = ov.get('columns') or []
    ov_rows = ov.get('rows') or []
    if ov_cols and ov_rows:
        wide_ov = len(ov_cols) >= 11
        ov_table = r['Table'](
            title=_text(r, 'Run Overview', 'bold'),
            title_justify='left',
            box=r['box'].SIMPLE_HEAD if wide_ov else r['box'].ROUNDED,
            header_style='bold cyan',
            border_style='bright_black',
            pad_edge=not wide_ov,
            padding=(0, 1),
            expand=True,
        )
        ov_table.add_column('Run', style='bold cyan', min_width=10, overflow='fold')
        for col in ov_cols:
            ov_table.add_column(str(col['label']), justify='right')
        for row in ov_rows:
            vals = row.get('values') or {}
            cells: List[Any] = [_text(r, row['dir_name'], 'bold cyan')]
            for col in ov_cols:
                raw_v = vals.get(col['key'])
                prec = col.get('precision')
                if isinstance(raw_v, float) and not isinstance(raw_v, bool):
                    raw_v = round(raw_v, int(prec) if isinstance(prec, int) else 2)
                cells.append(_fmt(raw_v))
            ov_table.add_row(*cells)
        con.print(ov_table)

    for run in data.get('runs') or []:
        con.print()
        con.print(r['Rule'](_text(r, f'Run: {run["dir_name"]} ({run["name"]})', 'bold cyan'), align='left', style='cyan'))

        status_line = Text()
        status_line.append('Requests: ', style='bold dim')
        status_line.append(f'{run["succeed_requests"]}/{run["total_requests"]} succeeded (')
        status_line.append_text(_success_rate_text(r, run.get('success_rate')))
        status_line.append(')   |   ')
        status_line.append('Sample confidence: ', style='bold dim')
        status_line.append_text(_sample_tier_text(r, run.get('sample_tier')))
        con.print(status_line)

        # Percentiles
        pcts = run.get('percentiles') or []
        if pcts:
            t = _make_table(r, title='Percentiles')
            t.add_column('Pct', style='bold', no_wrap=True)
            for col in ('Lat (s)', 'TTFT (ms)', 'TPOT (ms)', 'ITL (ms)', 'Input Tok', 'Output Tok'):
                t.add_column(col, justify='right')
            for p in pcts:
                t.add_row(
                    str(p['percentile']),
                    _fmt(p.get('latency_s')),
                    _fmt(p.get('ttft_ms')),
                    _fmt(p.get('tpot_ms')),
                    _fmt(p.get('itl_ms')),
                    _fmt(p.get('input_tokens')),
                    _fmt(p.get('output_tokens')),
                )
            con.print(t)

        # Prefill & KV Cache
        pc = run.get('prefill_and_cache')
        if pc:
            con.print(Text('\nPrefill & KV Cache', style='bold'))
            summary = Text()
            summary.append('Cache Hit (overall): ', style='dim')
            summary.append_text(_pct_score_text(r, pc.get('overall_cache_hit_pct'), high=80.0, mid=50.0))
            summary.append('  |  Warm Turns (Turn >= 2): ', style='dim')
            summary.append_text(_pct_score_text(r, pc.get('warm_turns_cache_hit_pct'), high=80.0, mid=50.0))
            summary.append('  |  Cold Turn 1 TTFT P50/P90: ', style='dim')
            summary.append(f'{_fmt(pc.get("turn1_cold_ttft_p50_ms"), " ms")} / {_fmt(pc.get("turn1_cold_ttft_p90_ms"), " ms")}')
            summary.append('  |  Warm TTFT P50/P90: ', style='dim')
            summary.append(f'{_fmt(pc.get("warm_turns_ttft_p50_ms"), " ms")} / {_fmt(pc.get("warm_turns_ttft_p90_ms"), " ms")}')
            con.print(summary)
            if pc.get('ttft_by_tokens'):
                t = _make_table(r)
                t.add_column(f'Bucket ({pc["ttft_x_axis"]})', min_width=14)
                for col in ('Count', 'TTFT P50 (ms)', 'TTFT P90 (ms)', 'TTFT Mean (ms)'):
                    t.add_column(col, justify='right')
                for b in pc['ttft_by_tokens']:
                    t.add_row(_text(r, b['bucket']), str(b['count']), _fmt(b['p50']), _fmt(b['p90']), _fmt(b['mean']))
                con.print(t)

        # Decode & TPOT
        dec = run.get('decode_and_tpot')
        if dec and dec.get('count', 0) > 0:
            con.print(Text('\nDecode & TPOT Scaling', style='bold'))
            line = Text()
            line.append('TPOT: ', style='dim')
            line.append(f'P50={_fmt(dec.get("p50_ms"), " ms")}, P90={_fmt(dec.get("p90_ms"), " ms")}, Mean={_fmt(dec.get("mean_ms"), " ms")}')
            line.append('  |  Context slope: ', style='dim')
            slope = dec.get('slope_ms_per_10k_tokens')
            slope_style = 'yellow' if isinstance(slope, (int, float)) and slope >= 8.0 else ''
            line.append(f'{_fmt(slope, " ms / 10k tok")} (r={_fmt(dec.get("context_correlation_r"))})', style=slope_style)
            con.print(line)

            if dec.get('by_first_output_type'):
                bf = dec['by_first_output_type']
                txt = bf['text_or_reasoning_first']
                tool = bf['tool_call_first']
                fline = Text()
                fline.append('First Output Type: ', style='dim')
                fline.append(f'Text/Reasoning (n={txt["count"]}): TPOT P50={_fmt(txt["tpot_p50_ms"], " ms")}, TTFT P50={_fmt(txt["ttft_p50_ms"], " ms")}')
                fline.append('  |  ', style='dim')
                fline.append(f'Tool-call (n={tool["count"]}): TPOT P50={_fmt(tool["tpot_p50_ms"], " ms")}, TTFT P50={_fmt(tool["ttft_p50_ms"], " ms")}')
                con.print(fline)

            if dec.get('special_token_swallow_count'):
                con.print(
                    Text(
                        f'Special-token SSE swallowing detected: {dec["special_token_swallow_count"]} request(s) '
                        '(Median ITL >= 1.6x TPOT and sse_chunks < 0.75x completion_tokens).',
                        style='yellow',
                    )
                )

            if dec.get('by_context_length'):
                t = _make_table(r)
                t.add_column('Context Length', min_width=14)
                for col in ('Count', 'TPOT P50 (ms)', 'TPOT P90 (ms)', 'TPOT Mean (ms)'):
                    t.add_column(col, justify='right')
                for b in dec['by_context_length']:
                    t.add_row(_text(r, b['bucket']), str(b['count']), _fmt(b['p50']), _fmt(b['p90']), _fmt(b['mean']))
                con.print(t)

        # Wall-Clock Concurrency & Timeline
        tl = run.get('concurrency_and_timeline')
        if tl:
            con.print(Text('\nWall-Clock Concurrency & Timeline', style='bold'))
            tline1 = Text()
            tline1.append('Wall: ', style='dim')
            tline1.append(f'{tl["wall_duration_s"]}s')
            tline1.append('  |  In-flight (peak/avg/target): ', style='dim')
            tline1.append(f'{tl["peak_inflight"]} / {tl["avg_inflight"]} / {_fmt(tl.get("target_parallel"))} ')
            tline1.append(f'(util {_fmt(tl.get("utilization_pct"), "%")})')
            tline1.append('  |  Tail drain: ', style='dim')
            drain_pct = tl.get('tail_drain_pct') or 0
            drain_style = 'red' if drain_pct >= 35 else ('yellow' if drain_pct >= 20 else 'green')
            tline1.append(f'{tl["tail_drain_s"]}s ({drain_pct}%)', style=drain_style)
            con.print(tline1)

            tline2 = Text()
            tline2.append('Completion tok/s (peak/avg): ', style='dim')
            tline2.append(f'{tl["peak_completion_tok_s"]} / {tl["avg_completion_tok_s"]}')
            tline2.append('  |  Decode-only / Idle windows: ', style='dim')
            tline2.append(f'{tl["decode_only_windows"]} / {tl["idle_windows"]} (of {tl["bucket_count"]} buckets, dt={tl["bucket_dt_s"]}s)')
            con.print(tline2)

            if tl.get('workers'):
                t = _make_table(r, title='Worker Balance')
                for col in ('Worker', 'Traces', 'Requests', 'Wall Span (s)', 'Sum Trace Lat (s)'):
                    t.add_column(col, justify='right')
                for w in tl['workers']:
                    t.add_row(
                        str(w['worker_id']),
                        str(w['trace_count']),
                        str(w['request_count']),
                        str(w['span_s']),
                        str(w['active_s']),
                    )
                con.print(t)

            if tl.get('cache_drop_windows'):
                t = _make_table(r, title='Low-Cache-Hit Prefill Windows')
                t.add_column('Window (s)')
                for col in ('Prefills', 'Cache Hit (%)', 'New Prompt (tok/s)', 'TTFT P50 (ms)'):
                    t.add_column(col, justify='right')
                for w in tl['cache_drop_windows']:
                    t.add_row(
                        str(w['window_s']),
                        str(w['prefills']),
                        _pct_score_text(r, w.get('cache_hit_pct'), high=80.0, mid=50.0),
                        str(w['new_prompt_tok_s']),
                        _fmt(w.get('ttft_p50_ms')),
                    )
                con.print(t)

        # Slowest Traces
        tr_info = run.get('traces')
        if tr_info and tr_info.get('slowest_traces'):
            t = _make_table(r, title=f'Slowest Traces (top {len(tr_info["slowest_traces"])} of {tr_info["total_traces"]})', expand=True)
            t.add_column('Trace', style='bold', min_width=18, ratio=3, overflow='fold')
            for col in ('W', 'T', 'Lat(s)', '1st TTFT', 'Avg TTFT', 'TPOT', 'Hit%', 'Sem%', 'IoU%'):
                t.add_column(col, justify='right')
            for tr in tr_info['slowest_traces']:
                t.add_row(
                    _text(r, tr['display_name']),
                    _fmt(tr.get('worker_id')),
                    str(tr['turn_count']),
                    str(tr['trace_latency_s']),
                    _fmt(tr.get('first_turn_ttft_ms')),
                    _fmt(tr.get('avg_ttft_ms')),
                    _fmt(tr.get('avg_tpot_ms')),
                    _pct_score_text(r, tr.get('cache_hit_rate'), high=80.0, mid=50.0),
                    _pct_score_text(r, tr.get('semantic_score_pct')),
                    _pct_score_text(r, tr.get('raw_iou_pct')),
                )
            con.print(t)
            sample_trace = tr_info['slowest_traces'][0]['display_name']
            _print_drilldown_hint(con, r, 'Drill down', f'evalperf analyze trace "{rep["path"]}" --run {run["dir_name"]} --trace "{sample_trace}"')

        # Inline Accuracy
        ia = run.get('inline_accuracy')
        if ia:
            osl = ia.get('osl') or {}
            tinfo = ia.get('turns') or {}
            con.print(Text('\nInline Accuracy', style='bold'))
            il1 = Text()
            il1.append('Semantic: ', style='dim')
            il1.append_text(_pct_score_text(r, ia.get('semantic_score_pct')))
            il1.append('  |  Raw IoU: ', style='dim')
            il1.append_text(_pct_score_text(r, ia.get('raw_iou_pct')))
            il1.append('  |  Tool-Call Valid: ', style='dim')
            il1.append_text(_pct_score_text(r, ia.get('tool_call_validity_pct'), high=95.0, mid=80.0))
            il1.append('  |  Turns (scored/missing/excluded): ', style='dim')
            il1.append(f'{tinfo.get("scored")}/{tinfo.get("missing")}/{tinfo.get("excluded")}')
            con.print(il1)

            il2 = Text()
            il2.append('OSL: ', style='dim')
            il2.append(
                f'mean={_fmt(osl.get("mean_completion_tokens"), " tok")} '
                f'(expected={_fmt(osl.get("mean_expected_completion_tokens"), " tok")}), '
                f'Output/GT={_fmt(osl.get("token_length_ratio") or osl.get("char_length_ratio"), "x")}, '
            )
            near_max = osl.get('near_max_output_tokens_count', 0)
            il2.append(f'near max_output_tokens={near_max}', style='bold red' if near_max else 'dim')
            con.print(il2)

            if ia.get('lowest_score_turns'):
                t = _make_table(r, title='Lowest-Scoring Turns', expand=True)
                t.add_column('Idx', justify='right', style='cyan')
                t.add_column('Conversation', min_width=16, ratio=3, overflow='fold')
                t.add_column('T', justify='right')
                t.add_column('Domain')
                t.add_column('Sem%', justify='right')
                t.add_column('IoU%', justify='right')
                t.add_column('TC', justify='center')
                t.add_column('Comp', justify='right')
                t.add_column('GT -> Model', min_width=12, ratio=2, overflow='fold')
                for turn in ia['lowest_score_turns']:
                    conv_label = f"{turn['conversation_id']} #{turn['repeat']}" if (turn.get('repeat') or 1) > 1 else turn['conversation_id']
                    tc_val = turn.get('tool_call_valid')
                    tc_cell = _text(r, 'Yes', 'green') if tc_val is True else (_text(r, 'No', 'red') if tc_val is False else _text(r, '—', 'dim'))
                    actions = (
                        f"{','.join(turn.get('gt_semantic_actions') or [])} -> {','.join(turn.get('model_semantic_actions') or [])}"
                        if (turn.get('gt_semantic_actions') or turn.get('model_semantic_actions'))
                        else '—'
                    )
                    t.add_row(
                        str(turn['index']),
                        _text(r, conv_label),
                        str(turn['turn']),
                        _text(r, turn.get('domain') or '—'),
                        _pct_score_text(r, turn.get('semantic_score_pct')),
                        _pct_score_text(r, turn.get('raw_iou_pct')),
                        tc_cell,
                        _fmt(turn.get('completion_tokens')),
                        _text(r, actions),
                    )
                con.print(t)
                sample_idx = ia['lowest_score_turns'][0]['index']
                _print_drilldown_hint(con, r, 'Drill down', f'evalperf analyze turn "{rep["path"]}" --run {run["dir_name"]} --index {sample_idx}')

        # Outliers
        out = run.get('outliers')
        if out:
            if out.get('failed_requests'):
                t = _make_table(r, title='Failed Requests', expand=True)
                t.add_column('Row', justify='right', style='bold red')
                t.add_column('Req', justify='right')
                t.add_column('Trace', min_width=18, ratio=3, overflow='fold')
                t.add_column('T', justify='right')
                t.add_column('Lat(s)', justify='right')
                t.add_column('Prompt', justify='right')
                for req in out['failed_requests']:
                    t.add_row(
                        str(req['row_id']),
                        str((req['index'] or 0) + 1),
                        _text(r, _fmt(req.get('conversation_id') or req.get('trace_id'))),
                        _fmt(req.get('turn_index')),
                        _fmt(req.get('latency_s')),
                        str(req['prompt_tokens']),
                    )
                con.print(t)

            if out.get('slowest_requests'):
                t = _make_table(r, title='Slowest Requests (Outlier Anchors)', expand=True)
                t.add_column('Row', justify='right', style='cyan')
                t.add_column('Req', justify='right')
                t.add_column('Trace', min_width=16, ratio=3, overflow='fold')
                for col in ('T', 'Lat(s)', 'TTFT', 'TPOT', 'Prompt', 'Hit%', 'Comp', 'Inf'):
                    t.add_column(col, justify='right')
                for req in out['slowest_requests']:
                    t.add_row(
                        str(req['row_id']),
                        str((req['index'] or 0) + 1),
                        _text(r, _fmt(req.get('conversation_id') or req.get('trace_id'))),
                        _fmt(req.get('turn_index')),
                        _fmt(req.get('latency_s')),
                        _fmt(req.get('ttft_ms')),
                        _fmt(req.get('tpot_ms')),
                        str(req['prompt_tokens']),
                        _pct_score_text(r, req.get('cache_hit_pct'), high=80.0, mid=50.0),
                        str(req['completion_tokens']),
                        _fmt(req.get('in_flight_at_start')),
                    )
                con.print(t)
                sample_row = out['slowest_requests'][0]['row_id']
                _print_drilldown_hint(
                    con,
                    r,
                    'Drill down / KV repro',
                    f'evalperf analyze request "{rep["path"]}" --run {run["dir_name"]} --row-id {sample_row} [--repro repro.jsonl]',
                )


# ---------------------------------------------------------------------------
# 3. compare
# ---------------------------------------------------------------------------


def _build_delta_table(r: Dict[str, Any], title: str, rows: Sequence[Dict[str, Any]]) -> Any:
    t = _make_table(r, title=title, expand=True)
    t.add_column('Metric', style='bold', min_width=18, ratio=3, overflow='fold')
    t.add_column('Baseline', justify='right', min_width=10)
    t.add_column('Candidate', justify='right', min_width=10)
    t.add_column('Abs Δ', justify='right', min_width=10)
    t.add_column('Rel Δ', justify='right', min_width=7)
    t.add_column('Verdict', min_width=11)

    for row in rows:
        unit = row.get('unit') or ''
        sep = '' if unit in ('', '%', 'x') else ' '
        b_txt = f'{row["baseline"]}{sep}{unit}' if row['baseline'] is not None else '—'
        c_txt = f'{row["candidate"]}{sep}{unit}' if row['candidate'] is not None else '—'
        verdict = row.get('verdict') or 'neutral'
        de_emp = bool(row.get('de_emphasized'))
        style = _verdict_style(verdict, row.get('pct_delta'), de_emp)
        verdict_label = f'{verdict} (low-n)' if de_emp else verdict
        t.add_row(
            _text(r, row['label']),
            b_txt,
            c_txt,
            _text(r, _fmt_signed(row.get('abs_delta'), unit), style),
            _text(r, _fmt_pct_delta(row.get('pct_delta')), style),
            _text(r, verdict_label, style),
        )
    return t


def _format_trace_delta_cell(r: Dict[str, Any], cell: Dict[str, Any], lower_is_better: bool = True, suffix: str = '') -> Any:
    Text = r['Text']
    b = _fmt(cell.get('baseline'), suffix)
    c = _fmt(cell.get('candidate'), suffix)
    pct = cell.get('pct_delta')
    out = Text(f'{b}→{c}')
    if pct is not None:
        style = 'dim'
        if abs(pct) >= 1.0:
            improved = (pct < 0) if lower_is_better else (pct > 0)
            style = 'green' if improved else 'red'
        out.append(f'\n{_fmt_pct_delta(pct)}', style=style)
    return out


def render_comparison_rich(data: Dict[str, Any], console: Any = None, force_terminal: bool = False) -> None:
    con, r = _get_console(console, force_terminal=force_terminal)
    Text = r['Text']
    b = data['baseline']
    c = data['candidate']
    b_name = b.get('alias') or b.get('model') or b['path']
    c_name = c.get('alias') or c.get('model') or c['path']

    b_info = f'{b["path"]}  |  model={b.get("model") or "—"}  |  created={b.get("created_at") or "—"}'
    if b.get('description'):
        b_info += f'  |  desc={b["description"].replace(chr(10), " / ")}'
    c_info = f'{c["path"]}  |  model={c.get("model") or "—"}  |  created={c.get("created_at") or "—"}'
    if c.get('description'):
        c_info += f'  |  desc={c["description"].replace(chr(10), " / ")}'

    header_items: List[Any] = [_kv_grid(r, [('Baseline', b_info), ('Candidate', c_info)])]

    alerts = data.get('alerts') or {}
    if alerts.get('mode_conflict'):
        header_items.append(Text('[CRITICAL] Mode conflict: one report is input-only and the other is token-generation.', style='bold red'))
    for reason in alerts.get('mismatch_reasons') or []:
        header_items.append(Text(f'[WARN] Workload mismatch: {reason}', style='bold yellow'))
    if alerts.get('unmatched_runs'):
        header_items.append(
            Text(f'[INFO] {alerts["unmatched_runs"]} run(s) had no matching (Parallel, Rate) pair across reports.', style='cyan')
        )

    con.print(
        r['Panel'](
            r['Group'](*header_items),
            title=_text(r, f'Performance Comparison: {b_name} (Baseline) vs {c_name} (Candidate)', 'bold'),
            title_align='left',
            box=r['box'].ROUNDED,
            border_style='cyan',
        )
    )

    # Config Diff
    cfg = data.get('config_diff') or {}
    diffs = cfg.get('differences') or []
    if diffs:
        t = _make_table(r, title=f'Configuration Diff ({cfg.get("diff_count", len(diffs))} difference(s))', expand=True)
        t.add_column('Key', style='bold yellow', min_width=14)
        t.add_column('Baseline', ratio=2, overflow='fold')
        t.add_column('Candidate', ratio=2, overflow='fold')
        for row in diffs:
            t.add_row(_text(r, row['key']), _text(r, row['baseline']), _text(r, row['candidate']))
        con.print(t)
    else:
        con.print(Text('Configuration Diff: No differences detected between Baseline and Candidate.', style='dim'))

    # Highlights
    if data.get('highlights'):
        h_lines = []
        for h in data['highlights']:
            improved = h['verdict'] == 'improvement'
            tag = '[IMPROVED]' if improved else '[REGRESSED]'
            style = 'bold green' if improved else 'bold red'
            u = f' {h["unit"]}' if h.get('unit') and h['unit'] not in ('%', 'x') else (h.get('unit') or '')
            line = Text()
            line.append(tag, style=style)
            line.append(' ')
            line.append(str(h['run']), style='cyan')
            line.append(f'  {h["metric"]}: {h["baseline"]}{u} -> {h["candidate"]}{u} ')
            line.append(f'({_fmt_pct_delta(h["pct_delta"])})', style=style)
            h_lines.append(line)
        con.print(
            r['Panel'](
                r['Group'](*h_lines),
                title=_text(r, 'Key Highlights (|Δ| >= 3%)', 'bold'),
                title_align='left',
                box=r['box'].ROUNDED,
                border_style='bright_blue',
            )
        )

    # Cross-Run Summary
    cross = data.get('cross_run_summary') or []
    if cross:
        metric_keys = list(cross[0]['metrics'].keys())
        t = _make_table(r, title='Cross-Run Summary', show_lines=True, expand=True)
        t.add_column('Run', style='bold cyan', min_width=10)
        for k in metric_keys:
            t.add_column(str(cross[0]['metrics'][k]['label']), justify='right', overflow='fold')
        for row in cross:
            cells: List[Any] = [_text(r, row['badge'], 'bold cyan')]
            for k in metric_keys:
                m = row['metrics'].get(k)
                if not m:
                    cells.append(_text(r, '—', 'dim'))
                else:
                    cell = Text(f'{m["baseline"]}\n→ {m["candidate"]}')
                    pct = m.get('pct_delta')
                    if pct is not None:
                        cell.append('\n')
                        cell.append(_fmt_pct_delta(pct), style=_verdict_style(m.get('verdict'), pct))
                    cells.append(cell)
            t.add_row(*cells)
        con.print(t)

    # Matched Runs
    for mr in data.get('matched_runs') or []:
        con.print()
        con.print(
            r['Rule'](
                _text(r, f'Matched Run: {mr["badge"]}  (B: {mr["baseline_dir"]} vs C: {mr["candidate_dir"]})', 'bold cyan'),
                align='left',
                style='cyan',
            )
        )
        meta = Text()
        meta.append('Requests: ', style='bold dim')
        meta.append(f'B={mr["baseline_requests"]}, C={mr["candidate_requests"]}   |   ')
        meta.append('Sample confidence: ', style='bold dim')
        meta.append_text(_sample_tier_text(r, mr.get('sample_tier')))
        con.print(meta)

        if mr.get('core_deltas'):
            con.print(_build_delta_table(r, 'Core Performance Delta', mr['core_deltas']))
        if mr.get('inline_accuracy_deltas'):
            con.print(_build_delta_table(r, 'Inline Accuracy Delta', mr['inline_accuracy_deltas']))
        if mr.get('percentile_deltas'):
            con.print(_build_delta_table(r, 'Percentile Delta', mr['percentile_deltas']))

        mt = mr.get('matched_traces')
        if mt and mt.get('top_latency_changes'):
            t = _make_table(
                r,
                title=(
                    f'Matched Traces ({mt["matched_count"]} matched, '
                    f'B-unmatched={mt["unmatched_baseline"]}, C-unmatched={mt["unmatched_candidate"]})'
                ),
                show_lines=True,
                expand=True,
            )
            t.add_column('Trace', style='bold', min_width=16, ratio=3, overflow='fold')
            t.add_column('T', justify='right')
            t.add_column('Lat(s)', justify='right')
            t.add_column('TTFT(ms)', justify='right')
            t.add_column('TPOT(ms)', justify='right')
            t.add_column('Hit%', justify='right')
            t.add_column('Sem%', justify='right')
            t.add_column('IoU%', justify='right')
            for row in mt['top_latency_changes']:
                turns_txt = (
                    f'{row["baseline_turns"]}'
                    if row['baseline_turns'] == row['candidate_turns']
                    else f'B:{row["baseline_turns"]}/C:{row["candidate_turns"]}'
                )
                t.add_row(
                    _text(r, row['display_name']),
                    turns_txt,
                    _format_trace_delta_cell(r, row['latency_s'], lower_is_better=True),
                    _format_trace_delta_cell(r, row['avg_ttft_ms'], lower_is_better=True),
                    _format_trace_delta_cell(r, row['avg_tpot_ms'], lower_is_better=True),
                    f'{_fmt(row["cache_hit_pct"]["baseline"], "%")}→{_fmt(row["cache_hit_pct"]["candidate"], "%")}',
                    f'{_fmt(row["semantic_score_pct"]["baseline"], "%")}→{_fmt(row["semantic_score_pct"]["candidate"], "%")}',
                    f'{_fmt(row["raw_iou_pct"]["baseline"], "%")}→{_fmt(row["raw_iou_pct"]["candidate"], "%")}',
                )
            con.print(t)


# ---------------------------------------------------------------------------
# 4. trace
# ---------------------------------------------------------------------------


def render_trace_rich(data: Dict[str, Any], console: Any = None, force_terminal: bool = False) -> None:
    con, r = _get_console(console, force_terminal=force_terminal)
    tr = data['trace']

    pairs = [
        ('Report / Run', f'{data["report_path"]}  ·  {data["run"]}'),
        ('trace_id', f'{tr["trace_id"]}   |   worker={_fmt(tr.get("worker_id"))}   |   turns={tr["turn_count"]}   |   latency={tr["trace_latency_s"]}s'),
        (
            'Timings',
            f'1st TTFT={_fmt(tr.get("first_turn_ttft_ms"), " ms")}   |   '
            f'Avg TTFT={_fmt(tr.get("avg_ttft_ms"), " ms")}   |   '
            f'Avg TPOT={_fmt(tr.get("avg_tpot_ms"), " ms")}   |   '
            f'Cache Hit={_fmt(tr.get("cache_hit_rate"), "%")}',
        ),
    ]
    con.print(
        r['Panel'](
            _kv_grid(r, pairs),
            title=_text(r, f'Trace: {tr["display_name"]}', 'bold'),
            title_align='left',
            box=r['box'].ROUNDED,
            border_style='cyan',
        )
    )

    t = _make_table(r, title='Per-Turn Request Timings', expand=True)
    t.add_column('Row', justify='right', style='cyan')
    for col in ('T', 'Start', 'Lat(s)', 'TTFT', 'TPOT', 'ITL', 'Prompt', 'Hit%', 'Comp'):
        t.add_column(col, justify='right')
    t.add_column('Out')
    t.add_column('Inf', justify='right')
    t.add_column('OK', justify='center')

    for req in data.get('requests') or []:
        ok_txt = _text(r, 'OK', 'green') if req['success'] else _text(r, 'FAIL', 'bold red')
        t.add_row(
            str(req['row_id']),
            str(req['turn_index']),
            _fmt(req.get('start_offset_s')),
            _fmt(req.get('latency_s')),
            _fmt(req.get('ttft_ms')),
            _fmt(req.get('tpot_ms')),
            _fmt(req.get('median_itl_ms')),
            str(req['prompt_tokens']),
            _pct_score_text(r, req.get('cache_hit_pct'), high=80.0, mid=50.0),
            str(req['completion_tokens']),
            _fmt(req.get('first_output_type')),
            _fmt(req.get('in_flight_at_start')),
            ok_txt,
        )
    con.print(t)

    if data.get('inline_accuracy_turns'):
        at = _make_table(r, title='Per-Turn Inline Accuracy', expand=True)
        at.add_column('Idx', justify='right', style='cyan')
        at.add_column('T', justify='right')
        at.add_column('Domain')
        at.add_column('Sem%', justify='right')
        at.add_column('IoU%', justify='right')
        at.add_column('TC', justify='center')
        at.add_column('Comp', justify='right')
        at.add_column('Exp', justify='right')
        at.add_column('GT -> Model Actions', min_width=12, ratio=2, overflow='fold')
        at.add_column('GT -> Model Targets', min_width=12, ratio=2, overflow='fold')
        for item in data['inline_accuracy_turns']:
            tc_val = item.get('tool_call_valid')
            tc_cell = _text(r, 'Yes', 'green') if tc_val is True else (_text(r, 'No', 'red') if tc_val is False else _text(r, '—', 'dim'))
            actions = (
                f"{','.join(item.get('gt_semantic_actions') or [])} -> {','.join(item.get('model_semantic_actions') or [])}"
                if (item.get('gt_semantic_actions') or item.get('model_semantic_actions'))
                else '—'
            )
            targets = (
                f"{','.join(item.get('gt_targets') or [])} -> {','.join(item.get('model_targets') or [])}"
                if (item.get('gt_targets') or item.get('model_targets'))
                else '—'
            )
            at.add_row(
                str(item['inline_index']),
                str(item['turn']),
                _text(r, item.get('domain') or '—'),
                _pct_score_text(r, item.get('semantic_score_pct')),
                _pct_score_text(r, item.get('raw_iou_pct')),
                tc_cell,
                _fmt(item.get('completion_tokens')),
                _fmt(item.get('expected_completion_tokens')),
                _text(r, actions),
                _text(r, targets),
            )
        con.print(at)


# ---------------------------------------------------------------------------
# 5. turn
# ---------------------------------------------------------------------------


def _render_message_panel(con: Any, r: Dict[str, Any], title: str, msg: Optional[Dict[str, Any]], border_style: str) -> None:
    Text = r['Text']
    if not msg:
        con.print(
            r['Panel'](
                Text('None / Missing', style='dim italic'),
                title=_text(r, title, 'bold'),
                title_align='left',
                box=r['box'].ROUNDED,
                border_style=border_style,
            )
        )
        return

    blocks: List[Any] = []
    if msg.get('reasoning_content'):
        blocks.append(Text('Reasoning', style='bold dim'))
        blocks.append(Text(str(msg['reasoning_content']), style='dim'))
    if msg.get('content'):
        if blocks:
            blocks.append(Text(''))
        blocks.append(Text('Content', style='bold'))
        blocks.append(Text(str(msg['content'])))
    if msg.get('tool_calls'):
        if blocks:
            blocks.append(Text(''))
        blocks.append(Text('Tool Calls', style='bold cyan'))
        blocks.append(r['Syntax'](json.dumps(msg['tool_calls'], ensure_ascii=False, indent=2), 'json', word_wrap=True))
    if not blocks:
        blocks.append(Text('(empty message)', style='dim italic'))

    con.print(
        r['Panel'](
            r['Group'](*blocks),
            title=_text(r, title, 'bold'),
            title_align='left',
            box=r['box'].ROUNDED,
            border_style=border_style,
        )
    )


def render_turn_rich(data: Dict[str, Any], console: Any = None, force_terminal: bool = False) -> None:
    con, r = _get_console(console, force_terminal=force_terminal)
    Text = r['Text']
    sc = data.get('scoring') or {}

    score_line = Text()
    score_line.append('Semantic: ', style='dim')
    score_line.append_text(_pct_score_text(r, sc.get('semantic_score_pct')))
    score_line.append('   |   Raw IoU: ', style='dim')
    score_line.append_text(_pct_score_text(r, sc.get('raw_iou_pct')))
    score_line.append('   |   Tool-Call Valid: ', style='dim')
    tc = sc.get('tool_call_valid')
    score_line.append('Yes' if tc is True else ('No' if tc is False else '—'), style='green' if tc is True else ('red' if tc is False else 'dim'))

    ds_turn = data.get('dataset_turn')
    turn_label = f'{data["turn"]} (msg #{ds_turn})' if ds_turn is not None and ds_turn != data['turn'] else f'{data["turn"]}'
    pairs: List[tuple] = [
        ('Report / Run', f'{data["report_path"]}  ·  {data["run"]}'),
        (
            'Conversation',
            f'{data["conversation_id"]} (repeat={_fmt(data.get("repeat"), fallback="1")})   |   '
            f'Turn: {turn_label}   |   Domain: {data["domain"]}   |   Missing: {data["missing"]}',
        ),
        ('Scores', score_line),
        ('Tokens', f'completion={_fmt(sc.get("completion_tokens"))} (expected={_fmt(sc.get("expected_completion_tokens"))})'),
    ]
    if sc.get('gt_semantic_actions') or sc.get('model_semantic_actions'):
        pairs.append(('Semantic Actions', f'GT={sc.get("gt_semantic_actions")}  vs  Model={sc.get("model_semantic_actions")}'))
    if sc.get('gt_actions') or sc.get('model_actions'):
        pairs.append(('Raw Executables', f'GT={sc.get("gt_actions")}  vs  Model={sc.get("model_actions")}'))
    if sc.get('gt_targets') or sc.get('model_targets'):
        pairs.append(('Target Paths', f'GT={sc.get("gt_targets")}  vs  Model={sc.get("model_targets")}'))
    if sc.get('gt_intents') or sc.get('model_intent'):
        pairs.append(('Intents', f'GT={sc.get("gt_intents")}  vs  Model={sc.get("model_intent")}'))

    con.print(
        r['Panel'](
            _kv_grid(r, pairs),
            title=_text(r, f'Inline Accuracy Turn #{data["index"]}', 'bold'),
            title_align='left',
            box=r['box'].ROUNDED,
            border_style='cyan',
        )
    )
    _render_message_panel(con, r, 'Expected Reference', data.get('expected'), border_style='green')
    _render_message_panel(con, r, 'Actual Model Output', data.get('model'), border_style='yellow')


# ---------------------------------------------------------------------------
# 6. request
# ---------------------------------------------------------------------------


def render_request_rich(data: Dict[str, Any], console: Any = None, force_terminal: bool = False) -> None:
    con, r = _get_console(console, force_terminal=force_terminal)
    Text = r['Text']
    m = data.get('metrics') or {}
    conv = data.get('conversation') or {}

    pairs: List[tuple] = []
    if data.get('report_alias'):
        pairs.append(('Report', str(data['report_alias'])))
    pairs.append(('Path', str(data['report_path'])))
    pairs.append(('Run', str(data['run'])))
    if m:
        conv_id = m.get('conversation_id')
        trace_id = m.get('trace_id')
        if conv_id and trace_id and str(conv_id) != str(trace_id):
            trace_val = f'{conv_id}  (trace_id={trace_id})'
        else:
            trace_val = _fmt(conv_id or trace_id)
        pairs.append(('Trace', trace_val))
        pairs.append(('Turn', _fmt(m.get('turn_index'))))
        pairs.append(
            (
                'Status',
                f'Success={m.get("success")}   |   In-flight={_fmt(m.get("in_flight_at_start"))}',
            )
        )
        pairs.append(
            (
                'Timings',
                f'Latency={_fmt(m.get("latency_s"), "s")}   |   TTFT={_fmt(m.get("ttft_ms"), " ms")}   |   '
                f'TPOT={_fmt(m.get("tpot_ms"), " ms")}   |   Median ITL={_fmt(m.get("median_itl_ms"), " ms")}',
            )
        )
        pairs.append(
            (
                'Tokens',
                f'prompt={m.get("prompt_tokens")}, cached={_fmt(m.get("cached_tokens"))} ({_fmt(m.get("cache_hit_pct"), "%")}), '
                f'uncached={_fmt(m.get("uncached_tokens"))}, '
                f'completion={m.get("completion_tokens")} (sse_chunks={_fmt(m.get("sse_chunks"))}, first_output={_fmt(m.get("first_output_type"))})',
            )
        )
    if conv.get('request_body_summary'):
        pairs.append(('Request Params', json.dumps(conv['request_body_summary'], ensure_ascii=False)))
    if data.get('repro'):
        rp = data['repro']
        lvl = str(rp.get('level') or 'l0').upper()
        if rp.get('line_count') and str(rp.get('level') or 'l0').lower() != 'l0':
            step_desc = f'{rp["line_count"]} steps (warmup={rp.get("warmup_count", 0)}, target={rp["target_message_count"]} msgs)'
        elif rp.get('has_warmup'):
            step_desc = f'warmup={rp["warmup_message_count"]} msgs, target={rp["target_message_count"]} msgs'
        else:
            step_desc = f'single-step target={rp["target_message_count"]} msgs'
        pairs.append(
            (
                f'KV Repro ({lvl})',
                _text(r, f'{rp["output_path"]} (mode={rp["mode"]}, {step_desc}, {rp["bytes"]} bytes)', 'bold green'),
            )
        )

    con.print(
        r['Panel'](
            _kv_grid(r, pairs),
            title=_text(r, f'Request row_id={data["row_id"]}', 'bold'),
            title_align='left',
            box=r['box'].ROUNDED,
            border_style='cyan',
        )
    )

    if not data.get('show_content'):
        return

    con.print(
        r['Rule'](
            _text(r, f'Turn Input & Output (mode={conv.get("mode")}, total_messages={_fmt(conv.get("total_messages"))})', 'bold'),
            align='left',
            style='bright_blue',
        )
    )

    role_colors = {'system': 'magenta', 'user': 'blue', 'assistant': 'green', 'tool': 'yellow'}
    input_msgs = conv.get('input_messages')
    output_msg = conv.get('output_message')
    if (isinstance(input_msgs, list) and input_msgs) or isinstance(output_msg, dict):
        if isinstance(input_msgs, list):
            for idx, msg in enumerate(input_msgs, 1):
                role = msg.get('role', 'unknown') if isinstance(msg, dict) else 'unknown'
                border = role_colors.get(str(role).lower(), 'blue')
                label = f'Input ({role})' if len(input_msgs) == 1 else f'Input {idx} ({role})'
                _render_message_panel(con, r, label, msg if isinstance(msg, dict) else {'content': str(msg)}, border)
        if isinstance(output_msg, dict):
            role = output_msg.get('role', 'assistant')
            _render_message_panel(con, r, f'Output ({role})', output_msg, role_colors.get(str(role).lower(), 'green'))
    else:
        if conv.get('prompt'):
            con.print(
                r['Panel'](
                    Text(str(conv['prompt'])),
                    title=_text(r, 'Input', 'bold'),
                    title_align='left',
                    box=r['box'].ROUNDED,
                    border_style='blue',
                )
            )
        if conv.get('reply'):
            con.print(
                r['Panel'](
                    Text(str(conv['reply'])),
                    title=_text(r, 'Output', 'bold'),
                    title_align='left',
                    box=r['box'].ROUNDED,
                    border_style='green',
                )
            )
