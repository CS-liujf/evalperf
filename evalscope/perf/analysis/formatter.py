"""Compact, LLM-friendly Markdown formatters for ``evalscope.perf.analysis`` outputs."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence


def _fmt(val: Any, suffix: str = '', fallback: str = '—') -> str:
    if val is None or val == '':
        return fallback
    if isinstance(val, bool):
        return 'Yes' if val else 'No'
    return f'{val}{suffix}'


def _fmt_signed(val: Optional[float], unit: Optional[str] = None) -> str:
    if val is None:
        return '—'
    sign = '+' if val > 0 else ''
    u = '' if not unit else ('pp' if unit == '%' else unit)
    sep = '' if u in ('', '%', 'x') else ' '
    return f'{sign}{val}{sep}{u}'


def _fmt_pct_delta(pct: Optional[float]) -> str:
    if pct is None:
        return '—'
    sign = '+' if pct > 0 else ''
    return f'{sign}{pct}%'


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    if not rows:
        return '_No rows._'
    head = '| ' + ' | '.join(str(h) for h in headers) + ' |'
    sep = '| ' + ' | '.join('---' for _ in headers) + ' |'
    body = ['| ' + ' | '.join(str(c).replace('|', '\\|').replace('\n', ' ') for c in row) + ' |' for row in rows]
    return '\n'.join([head, sep, *body])


def format_report_list_md(data: Dict[str, Any]) -> str:
    lines = [
        f'# Performance Reports (`{data["root"]}`)',
        f'Showing {len(data["reports"])} of {data["matched"]} matched ({data["total"]} total).',
        '',
    ]
    rows = []
    for r in data['reports']:
        conc = ','.join(str(c) for c in (r.get('concurrency') or [])) or '—'
        desc = (r.get('description') or '').strip().replace('\n', ' / ')
        if len(desc) > 60:
            desc = desc[:57] + '...'
        rows.append(
            [
                r['ref'],
                r['path'],
                r.get('alias') or r.get('model') or '—',
                r.get('dataset') or '—',
                conc,
                r.get('total_requests', 0),
                f'{r.get("success_rate", 0)}%',
                r.get('best_rps', '—'),
                f'{r.get("best_latency", "—")}s',
                r.get('created_at') or '—',
                desc or '—',
            ]
        )
    lines.append(
        _md_table(
            ['Ref', 'Path', 'Alias / Model', 'Dataset', 'Parallel', 'Reqs', 'Success', 'Best RPS', 'Best Lat', 'Created', 'Description'],
            rows,
        )
    )
    return '\n'.join(lines)


def _format_findings(findings: Sequence[Dict[str, Any]]) -> List[str]:
    if not findings:
        return ['- No automated anomalies triggered.']
    icon = {'critical': '[CRITICAL]', 'warn': '[WARN]', 'info': '[INFO]'}
    return [f'- **{icon.get(f["severity"], "[INFO]")}** (`{f["run"]}` · `{f["category"]}`) {f["message"]}' for f in findings]


def format_diagnosis_md(data: Dict[str, Any]) -> str:
    rep = data['report']
    title = rep.get('alias') or rep.get('model') or rep['path']
    lines: List[str] = [
        f'# Performance Diagnosis: {title}',
        '',
        f'- **Path**: `{rep["path"]}` (`{rep["abs_path"]}`)',
        f'- **Model**: `{rep.get("model") or "—"}` | **Dataset**: `{rep.get("dataset") or "—"}` | **API**: `{rep.get("api_type") or "—"}` | **Endpoint**: `{rep.get("endpoint") or "—"}`',
        f'- **Created**: `{rep.get("created_at")}` | **Runs**: {rep.get("num_runs")} | **Total Requests**: {rep.get("total_requests")}',
    ]
    if rep.get('dataset_path'):
        lines.append(f'- **Dataset Path**: `{rep["dataset_path"]}`')
    if rep.get('description'):
        lines.append(f'- **Description**: {rep["description"].replace(chr(10), " / ")}')

    cfg = rep.get('configuration') or {}
    cfg_items = [f'{k}={v}' for k, v in cfg.items() if k not in ('api', 'dataset', 'dataset_path') and str(v).strip()]
    if cfg_items:
        lines.append(f'- **Config**: `{", ".join(cfg_items)}`')

    lines.extend(['', '## Automated Findings', *_format_findings(data.get('findings') or [])])

    ov = data.get('overview') or {}
    ov_cols = ov.get('columns') or []
    ov_rows = ov.get('rows') or []
    if ov_cols and ov_rows:
        lines.extend(['', '## Run Overview'])
        headers = ['Run', *[c['label'] for c in ov_cols]]
        tbl_rows = []
        for r in ov_rows:
            vals = r.get('values') or {}
            cells = [r['dir_name']]
            for c in ov_cols:
                raw_v = vals.get(c['key'])
                prec = c.get('precision')
                if isinstance(raw_v, float) and not isinstance(raw_v, bool):
                    raw_v = round(raw_v, int(prec) if isinstance(prec, int) else 2)
                cells.append(_fmt(raw_v))
            tbl_rows.append(cells)
        lines.append(_md_table(headers, tbl_rows))

    for run in data.get('runs') or []:
        lines.extend(
            [
                '',
                f'## Run: `{run["dir_name"]}` ({run["name"]})',
                f'- **Requests**: {run["succeed_requests"]}/{run["total_requests"]} succeeded ({run["success_rate"]}%) | **Sample confidence**: `{run["sample_tier"]}`',
            ]
        )

        # Percentiles
        pcts = run.get('percentiles') or []
        if pcts:
            lines.extend(['', '### Percentiles'])
            lines.append(
                _md_table(
                    ['Percentile', 'Latency (s)', 'TTFT (ms)', 'TPOT (ms)', 'ITL (ms)', 'Input Tok', 'Output Tok'],
                    [
                        [
                            p['percentile'],
                            _fmt(p.get('latency_s')),
                            _fmt(p.get('ttft_ms')),
                            _fmt(p.get('tpot_ms')),
                            _fmt(p.get('itl_ms')),
                            _fmt(p.get('input_tokens')),
                            _fmt(p.get('output_tokens')),
                        ]
                        for p in pcts
                    ],
                )
            )

        # Prefill & KV Cache
        pc = run.get('prefill_and_cache')
        if pc:
            lines.extend(['', '### Prefill & KV Cache'])
            summary_bits = [
                f'Cache Hit (overall): {_fmt(pc.get("overall_cache_hit_pct"), "%")}',
                f'Warm Turns (Turn >= 2) Cache Hit: {_fmt(pc.get("warm_turns_cache_hit_pct"), "%")}',
                f'Cold Turn 1 TTFT P50/P90: {_fmt(pc.get("turn1_cold_ttft_p50_ms"), " ms")} / {_fmt(pc.get("turn1_cold_ttft_p90_ms"), " ms")}',
                f'Warm Turns TTFT P50/P90: {_fmt(pc.get("warm_turns_ttft_p50_ms"), " ms")} / {_fmt(pc.get("warm_turns_ttft_p90_ms"), " ms")}',
            ]
            lines.append('- ' + ' | '.join(summary_bits))
            if pc.get('ttft_by_tokens'):
                lines.append(
                    _md_table(
                        [f'Bucket ({pc["ttft_x_axis"]})', 'Count', 'TTFT P50 (ms)', 'TTFT P90 (ms)', 'TTFT Mean (ms)'],
                        [[b['bucket'], b['count'], _fmt(b['p50']), _fmt(b['p90']), _fmt(b['mean'])] for b in pc['ttft_by_tokens']],
                    )
                )

        # Decode & TPOT
        dec = run.get('decode_and_tpot')
        if dec and dec.get('count', 0) > 0:
            lines.extend(['', '### Decode & TPOT Scaling'])
            lines.append(
                f'- **TPOT**: P50={_fmt(dec.get("p50_ms"), " ms")}, P90={_fmt(dec.get("p90_ms"), " ms")}, Mean={_fmt(dec.get("mean_ms"), " ms")} | '
                f'**Context slope**: {_fmt(dec.get("slope_ms_per_10k_tokens"), " ms / 10k tok")} (r={_fmt(dec.get("context_correlation_r"))})'
            )
            if dec.get('by_first_output_type'):
                bf = dec['by_first_output_type']
                txt = bf['text_or_reasoning_first']
                tool = bf['tool_call_first']
                lines.append(
                    f'- **By First Output Type**: Text/Reasoning first (n={txt["count"]}): TPOT P50={_fmt(txt["tpot_p50_ms"], " ms")}, TTFT P50={_fmt(txt["ttft_p50_ms"], " ms")} | '
                    f'Tool-call first (n={tool["count"]}): TPOT P50={_fmt(tool["tpot_p50_ms"], " ms")}, TTFT P50={_fmt(tool["ttft_p50_ms"], " ms")}'
                )
            if dec.get('special_token_swallow_count'):
                lines.append(f'- **Special-token SSE swallowing detected**: {dec["special_token_swallow_count"]} request(s) with Median ITL >= 1.6x TPOT and sse_chunks < 0.75x completion_tokens.')
            if dec.get('by_context_length'):
                lines.append(
                    _md_table(
                        ['Context Length', 'Count', 'TPOT P50 (ms)', 'TPOT P90 (ms)', 'TPOT Mean (ms)'],
                        [[b['bucket'], b['count'], _fmt(b['p50']), _fmt(b['p90']), _fmt(b['mean'])] for b in dec['by_context_length']],
                    )
                )

        # Concurrency & Wall-Clock Timeline
        tl = run.get('concurrency_and_timeline')
        if tl:
            lines.extend(['', '### Wall-Clock Concurrency & Timeline'])
            lines.append(
                f'- **Wall duration**: {tl["wall_duration_s"]}s | **In-flight (peak / avg / target)**: {tl["peak_inflight"]} / {tl["avg_inflight"]} / {_fmt(tl.get("target_parallel"))} '
                f'(utilization {_fmt(tl.get("utilization_pct"), "%")}) | **Tail drain**: {tl["tail_drain_s"]}s ({tl["tail_drain_pct"]}%)'
            )
            lines.append(
                f'- **Completion throughput (peak / avg)**: {tl["peak_completion_tok_s"]} / {tl["avg_completion_tok_s"]} tok/s | '
                f'**Decode-only / Idle windows**: {tl["decode_only_windows"]} / {tl["idle_windows"]} (of {tl["bucket_count"]} buckets, dt={tl["bucket_dt_s"]}s)'
            )
            if tl.get('workers'):
                lines.append(
                    _md_table(
                        ['Worker', 'Traces', 'Requests', 'Wall Span (s)', 'Sum Trace Latency (s)'],
                        [[w['worker_id'], w['trace_count'], w['request_count'], w['span_s'], w['active_s']] for w in tl['workers']],
                    )
                )
            if tl.get('cache_drop_windows'):
                lines.append('Low-cache-hit prefill windows:')
                lines.append(
                    _md_table(
                        ['Window (s)', 'Prefills', 'Cache Hit (%)', 'New Prompt (tok/s)', 'TTFT P50 (ms)'],
                        [
                            [w['window_s'], w['prefills'], w['cache_hit_pct'], w['new_prompt_tok_s'], _fmt(w.get('ttft_p50_ms'))]
                            for w in tl['cache_drop_windows']
                        ],
                    )
                )

        # Traces
        tr_info = run.get('traces')
        if tr_info and tr_info.get('slowest_traces'):
            lines.extend(['', f'### Slowest Traces (top {len(tr_info["slowest_traces"])} of {tr_info["total_traces"]})'])
            lines.append(
                _md_table(
                    ['Trace', 'Worker', 'Turns', 'Latency (s)', '1st TTFT (ms)', 'Avg TTFT (ms)', 'Avg TPOT (ms)', 'Cache Hit', 'Semantic', 'Raw IoU'],
                    [
                        [
                            t['display_name'],
                            _fmt(t.get('worker_id')),
                            t['turn_count'],
                            t['trace_latency_s'],
                            _fmt(t.get('first_turn_ttft_ms')),
                            _fmt(t.get('avg_ttft_ms')),
                            _fmt(t.get('avg_tpot_ms')),
                            _fmt(t.get('cache_hit_rate'), '%'),
                            _fmt(t.get('semantic_score_pct'), '%'),
                            _fmt(t.get('raw_iou_pct'), '%'),
                        ]
                        for t in tr_info['slowest_traces']
                    ],
                )
            )
            sample_trace = tr_info['slowest_traces'][0]['display_name']
            lines.append(f'_Drill down:_ `evalperf analyze trace "{rep["path"]}" --run {run["dir_name"]} --trace "{sample_trace}"`')

        # Inline Accuracy
        ia = run.get('inline_accuracy')
        if ia:
            osl = ia.get('osl') or {}
            tinfo = ia.get('turns') or {}
            lines.extend(['', '### Inline Accuracy'])
            lines.append(
                f'- **Semantic Score**: {_fmt(ia.get("semantic_score_pct"), "%")} | **Raw IoU**: {_fmt(ia.get("raw_iou_pct"), "%")} | '
                f'**Tool-Call Valid**: {_fmt(ia.get("tool_call_validity_pct"), "%")} | '
                f'**Turns (scored/missing/excluded)**: {tinfo.get("scored")}/{tinfo.get("missing")}/{tinfo.get("excluded")}'
            )
            lines.append(
                f'- **OSL**: mean={_fmt(osl.get("mean_completion_tokens"), " tok")} (expected={_fmt(osl.get("mean_expected_completion_tokens"), " tok")}), '
                f'Output/GT ratio={_fmt(osl.get("token_length_ratio") or osl.get("char_length_ratio"), "x")}, '
                f'near max_output_tokens={osl.get("near_max_output_tokens_count", 0)}'
            )
            if ia.get('lowest_score_turns'):
                lines.append('Lowest-scoring turns:')
                lines.append(
                    _md_table(
                        ['Index', 'Conversation', 'Turn', 'Domain', 'Semantic', 'Raw IoU', 'TC Valid', 'Comp Tok', 'GT -> Model Actions'],
                        [
                            [
                                t['index'],
                                f"{t['conversation_id']} #{t['repeat']}" if (t.get('repeat') or 1) > 1 else t['conversation_id'],
                                t['turn'],
                                t.get('domain') or '—',
                                _fmt(t.get('semantic_score_pct'), '%'),
                                _fmt(t.get('raw_iou_pct'), '%'),
                                _fmt(t.get('tool_call_valid')),
                                _fmt(t.get('completion_tokens')),
                                f"{','.join(t.get('gt_semantic_actions') or [])} -> {','.join(t.get('model_semantic_actions') or [])}"
                                if (t.get('gt_semantic_actions') or t.get('model_semantic_actions'))
                                else '—',
                            ]
                            for t in ia['lowest_score_turns']
                        ],
                    )
                )
                sample_idx = ia['lowest_score_turns'][0]['index']
                lines.append(f'_Drill down:_ `evalperf analyze turn "{rep["path"]}" --run {run["dir_name"]} --index {sample_idx}`')

        # Request Outliers
        out = run.get('outliers')
        if out:
            if out.get('failed_requests'):
                lines.extend(['', '### Failed Requests'])
                lines.append(
                    _md_table(
                        ['Row ID', 'Req #', 'Trace', 'Turn', 'Latency (s)', 'Prompt Tok'],
                        [
                            [r['row_id'], (r['index'] or 0) + 1, _fmt(r.get('conversation_id') or r.get('trace_id')), _fmt(r.get('turn_index')), _fmt(r.get('latency_s')), r['prompt_tokens']]
                            for r in out['failed_requests']
                        ],
                    )
                )
            if out.get('slowest_requests'):
                lines.extend(['', '### Slowest Requests (Outlier Anchors)'])
                lines.append(
                    _md_table(
                        ['Row ID', 'Req #', 'Trace', 'Turn', 'Latency (s)', 'TTFT (ms)', 'TPOT (ms)', 'Prompt', 'Cache Hit', 'Comp', 'In-flight'],
                        [
                            [
                                r['row_id'],
                                (r['index'] or 0) + 1,
                                _fmt(r.get('conversation_id') or r.get('trace_id')),
                                _fmt(r.get('turn_index')),
                                _fmt(r.get('latency_s')),
                                _fmt(r.get('ttft_ms')),
                                _fmt(r.get('tpot_ms')),
                                r['prompt_tokens'],
                                _fmt(r.get('cache_hit_pct'), '%'),
                                r['completion_tokens'],
                                _fmt(r.get('in_flight_at_start')),
                            ]
                            for r in out['slowest_requests']
                        ],
                    )
                )
                sample_row = out['slowest_requests'][0]['row_id']
                lines.append(f'_Drill down / KV repro:_ `evalperf analyze request "{rep["path"]}" --run {run["dir_name"]} --row-id {sample_row} [--repro repro.jsonl]`')

    return '\n'.join(lines)


def _format_delta_table(rows: Sequence[Dict[str, Any]]) -> str:
    tbl = []
    for r in rows:
        unit = r.get('unit') or ''
        sep = '' if unit in ('', '%', 'x') else ' '
        b_txt = f'{r["baseline"]}{sep}{unit}' if r['baseline'] is not None else '—'
        c_txt = f'{r["candidate"]}{sep}{unit}' if r['candidate'] is not None else '—'
        verdict = r['verdict']
        if r.get('de_emphasized'):
            verdict = f'{verdict} (low-n)'
        tbl.append([r['label'], b_txt, c_txt, _fmt_signed(r.get('abs_delta'), unit), _fmt_pct_delta(r.get('pct_delta')), verdict])
    return _md_table(['Metric', 'Baseline', 'Candidate', 'Abs Δ', 'Rel Δ', 'Verdict'], tbl)


def format_comparison_md(data: Dict[str, Any]) -> str:
    b = data['baseline']
    c = data['candidate']
    b_name = b.get('alias') or b.get('model') or b['path']
    c_name = c.get('alias') or c.get('model') or c['path']
    lines = [
        f'# Performance Comparison: {b_name} (Baseline) vs {c_name} (Candidate)',
        '',
        f'- **Baseline**: `{b["path"]}` | model=`{b.get("model")}` | created=`{b.get("created_at")}`'
        + (f' | desc: {b["description"].replace(chr(10), " / ")}' if b.get('description') else ''),
        f'- **Candidate**: `{c["path"]}` | model=`{c.get("model")}` | created=`{c.get("created_at")}`'
        + (f' | desc: {c["description"].replace(chr(10), " / ")}' if c.get('description') else ''),
    ]

    alerts = data.get('alerts') or {}
    if alerts.get('mode_conflict'):
        lines.append('- **[CRITICAL]** Mode conflict: one report is input-only and the other is token-generation.')
    for reason in alerts.get('mismatch_reasons') or []:
        lines.append(f'- **[WARN]** Workload mismatch: {reason}')
    if alerts.get('unmatched_runs'):
        lines.append(f'- **[INFO]** {alerts["unmatched_runs"]} run(s) had no matching `(Parallel, Rate)` pair across reports.')

    # Config Diff
    cfg = data.get('config_diff') or {}
    lines.extend(['', f'## Configuration Diff ({cfg.get("diff_count", 0)} difference(s))'])
    if cfg.get('differences'):
        lines.append(_md_table(['Key', 'Baseline', 'Candidate'], [[r['key'], r['baseline'], r['candidate']] for r in cfg['differences']]))
    else:
        lines.append('_No configuration differences detected between Baseline and Candidate._')

    # Highlights
    if data.get('highlights'):
        lines.extend(['', '## Key Highlights (|Δ| >= 3%)'])
        for h in data['highlights']:
            tag = 'IMPROVED' if h['verdict'] == 'improvement' else 'REGRESSED'
            u = f' {h["unit"]}' if h.get('unit') and h['unit'] not in ('%', 'x') else (h.get('unit') or '')
            lines.append(f'- **[{tag}]** (`{h["run"]}`) {h["metric"]}: {h["baseline"]}{u} -> {h["candidate"]}{u} ({_fmt_pct_delta(h["pct_delta"])})')

    # Cross-Run Summary
    cross = data.get('cross_run_summary') or []
    if cross:
        lines.extend(['', '## Cross-Run Summary'])
        metric_keys = list(cross[0]['metrics'].keys())
        headers = ['Run', *[cross[0]['metrics'][k]['label'] for k in metric_keys]]
        rows = []
        for row in cross:
            cells = [row['badge']]
            for k in metric_keys:
                m = row['metrics'].get(k)
                if not m:
                    cells.append('—')
                else:
                    cells.append(f'{m["baseline"]} -> {m["candidate"]} ({_fmt_pct_delta(m["pct_delta"])})')
            rows.append(cells)
        lines.append(_md_table(headers, rows))

    # Matched Runs
    for mr in data.get('matched_runs') or []:
        lines.extend(
            [
                '',
                f'## Matched Run: {mr["badge"]} (B: `{mr["baseline_dir"]}`, C: `{mr["candidate_dir"]}`)',
                f'- **Requests**: B={mr["baseline_requests"]}, C={mr["candidate_requests"]} | **Sample confidence**: `{mr["sample_tier"]}`',
            ]
        )
        if mr.get('core_deltas'):
            lines.extend(['', '### Core Performance Delta', _format_delta_table(mr['core_deltas'])])
        if mr.get('inline_accuracy_deltas'):
            lines.extend(['', '### Inline Accuracy Delta', _format_delta_table(mr['inline_accuracy_deltas'])])
        if mr.get('percentile_deltas'):
            lines.extend(['', '### Percentile Delta', _format_delta_table(mr['percentile_deltas'])])

        mt = mr.get('matched_traces')
        if mt and mt.get('top_latency_changes'):
            lines.extend(
                [
                    '',
                    f'### Matched Traces ({mt["matched_count"]} matched, B-unmatched={mt["unmatched_baseline"]}, C-unmatched={mt["unmatched_candidate"]})',
                    'Top latency changes (Baseline -> Candidate):',
                    _md_table(
                        ['Trace', 'Turns', 'Latency (s)', 'Avg TTFT (ms)', 'Avg TPOT (ms)', 'Cache Hit', 'Semantic', 'Raw IoU'],
                        [
                            [
                                r['display_name'],
                                f'{r["baseline_turns"]}' if r['baseline_turns'] == r['candidate_turns'] else f'B:{r["baseline_turns"]}/C:{r["candidate_turns"]}',
                                f'{_fmt(r["latency_s"]["baseline"])} -> {_fmt(r["latency_s"]["candidate"])} ({_fmt_pct_delta(r["latency_s"]["pct_delta"])})',
                                f'{_fmt(r["avg_ttft_ms"]["baseline"])} -> {_fmt(r["avg_ttft_ms"]["candidate"])} ({_fmt_pct_delta(r["avg_ttft_ms"]["pct_delta"])})',
                                f'{_fmt(r["avg_tpot_ms"]["baseline"])} -> {_fmt(r["avg_tpot_ms"]["candidate"])} ({_fmt_pct_delta(r["avg_tpot_ms"]["pct_delta"])})',
                                f'{_fmt(r["cache_hit_pct"]["baseline"], "%")} -> {_fmt(r["cache_hit_pct"]["candidate"], "%")}',
                                f'{_fmt(r["semantic_score_pct"]["baseline"], "%")} -> {_fmt(r["semantic_score_pct"]["candidate"], "%")}',
                                f'{_fmt(r["raw_iou_pct"]["baseline"], "%")} -> {_fmt(r["raw_iou_pct"]["candidate"], "%")}',
                            ]
                            for r in mt['top_latency_changes']
                        ],
                    ),
                ]
            )

    return '\n'.join(lines)


def format_trace_md(data: Dict[str, Any]) -> str:
    tr = data['trace']
    lines = [
        f'# Trace: `{tr["display_name"]}` (`{data["report_path"]}` · `{data["run"]}`)',
        f'- **trace_id**: `{tr["trace_id"]}` | **worker**: `{_fmt(tr.get("worker_id"))}` | **turns**: {tr["turn_count"]} | **latency**: {tr["trace_latency_s"]}s',
        f'- **1st TTFT**: {_fmt(tr.get("first_turn_ttft_ms"), " ms")} | **Avg TTFT**: {_fmt(tr.get("avg_ttft_ms"), " ms")} | **Avg TPOT**: {_fmt(tr.get("avg_tpot_ms"), " ms")} | **Cache Hit**: {_fmt(tr.get("cache_hit_rate"), "%")}',
        '',
        '## Per-Turn Request Timings',
        _md_table(
            ['Row ID', 'Turn', 'Start (s)', 'Lat (s)', 'TTFT (ms)', 'TPOT (ms)', 'Med ITL', 'Prompt', 'Cache Hit', 'Comp', 'First Out', 'In-flight', 'OK'],
            [
                [
                    r['row_id'],
                    r['turn_index'],
                    _fmt(r.get('start_offset_s')),
                    _fmt(r.get('latency_s')),
                    _fmt(r.get('ttft_ms')),
                    _fmt(r.get('tpot_ms')),
                    _fmt(r.get('median_itl_ms')),
                    r['prompt_tokens'],
                    _fmt(r.get('cache_hit_pct'), '%'),
                    r['completion_tokens'],
                    _fmt(r.get('first_output_type')),
                    _fmt(r.get('in_flight_at_start')),
                    'OK' if r['success'] else 'FAIL',
                ]
                for r in data['requests']
            ],
        ),
    ]
    if data.get('inline_accuracy_turns'):
        lines.extend(
            [
                '',
                '## Per-Turn Inline Accuracy',
                _md_table(
                    ['Index', 'Turn', 'Domain', 'Semantic', 'Raw IoU', 'TC Valid', 'Comp Tok', 'Exp Tok', 'GT -> Model Actions', 'GT -> Model Targets'],
                    [
                        [
                            t['inline_index'],
                            t['turn'],
                            t.get('domain') or '—',
                            _fmt(t.get('semantic_score_pct'), '%'),
                            _fmt(t.get('raw_iou_pct'), '%'),
                            _fmt(t.get('tool_call_valid')),
                            _fmt(t.get('completion_tokens')),
                            _fmt(t.get('expected_completion_tokens')),
                            f"{','.join(t.get('gt_semantic_actions') or [])} -> {','.join(t.get('model_semantic_actions') or [])}"
                            if (t.get('gt_semantic_actions') or t.get('model_semantic_actions'))
                            else '—',
                            f"{','.join(t.get('gt_targets') or [])} -> {','.join(t.get('model_targets') or [])}"
                            if (t.get('gt_targets') or t.get('model_targets'))
                            else '—',
                        ]
                        for t in data['inline_accuracy_turns']
                    ],
                ),
            ]
        )
    return '\n'.join(lines)


def _format_message_block(title: str, msg: Optional[Dict[str, Any]]) -> List[str]:
    lines = [f'## {title}']
    if not msg:
        lines.append('_None / Missing_')
        return lines
    if msg.get('reasoning_content'):
        lines.extend(['### Reasoning', '```text', str(msg['reasoning_content']), '```'])
    if msg.get('content'):
        lines.extend(['### Content', '```text', str(msg['content']), '```'])
    if msg.get('tool_calls'):
        lines.extend(['### Tool Calls', '```json', json.dumps(msg['tool_calls'], ensure_ascii=False, indent=2), '```'])
    return lines


def format_turn_md(data: Dict[str, Any]) -> str:
    sc = data.get('scoring') or {}
    ds_turn = data.get('dataset_turn')
    turn_label = f'{data["turn"]} (msg #{ds_turn})' if ds_turn is not None and ds_turn != data['turn'] else f'{data["turn"]}'
    lines = [
        f'# Inline Accuracy Turn #{data["index"]} (`{data["report_path"]}` · `{data["run"]}`)',
        f'- **Conversation**: `{data["conversation_id"]}` (repeat={_fmt(data.get("repeat"), fallback="1")}) | **Turn**: {turn_label} | **Domain**: `{data["domain"]}` | **Missing**: {data["missing"]}',
        f'- **Semantic Score**: {_fmt(sc.get("semantic_score_pct"), "%")} | **Raw IoU**: {_fmt(sc.get("raw_iou_pct"), "%")} | **Tool-Call Valid**: {_fmt(sc.get("tool_call_valid"))}',
        f'- **Completion Tokens**: {_fmt(sc.get("completion_tokens"))} (expected: {_fmt(sc.get("expected_completion_tokens"))})',
    ]
    if sc.get('gt_semantic_actions') or sc.get('model_semantic_actions'):
        lines.append(f'- **Semantic Actions**: GT=`{sc.get("gt_semantic_actions")}` vs Model=`{sc.get("model_semantic_actions")}`')
    if sc.get('gt_actions') or sc.get('model_actions'):
        lines.append(f'- **Raw Executables**: GT=`{sc.get("gt_actions")}` vs Model=`{sc.get("model_actions")}`')
    if sc.get('gt_targets') or sc.get('model_targets'):
        lines.append(f'- **Target Paths**: GT=`{sc.get("gt_targets")}` vs Model=`{sc.get("model_targets")}`')
    if sc.get('gt_intents') or sc.get('model_intent'):
        lines.append(f'- **Intents**: GT=`{sc.get("gt_intents")}` vs Model=`{sc.get("model_intent")}`')

    lines.append('')
    lines.extend(_format_message_block('Expected Reference', data.get('expected')))
    lines.append('')
    lines.extend(_format_message_block('Actual Model Output', data.get('model')))
    return '\n'.join(lines)


def format_request_md(data: Dict[str, Any]) -> str:
    m = data.get('metrics') or {}
    conv = data.get('conversation') or {}
    lines = [f'# Request row_id={data["row_id"]}']
    if data.get('report_alias'):
        lines.append(f'- **Report**: `{data["report_alias"]}`')
    lines.append(f'- **Path**: `{data["report_path"]}`')
    lines.append(f'- **Run**: `{data["run"]}`')
    if m:
        conv_id = m.get('conversation_id')
        trace_id = m.get('trace_id')
        if conv_id and trace_id and str(conv_id) != str(trace_id):
            trace_val = f'`{conv_id}` (`trace_id={trace_id}`)'
        else:
            trace_val = f'`{_fmt(conv_id or trace_id)}`'
        lines.append(f'- **Trace**: {trace_val}')
        lines.append(f'- **Turn**: {_fmt(m.get("turn_index"))}')
        lines.append(f'- **Status**: Success={m.get("success")} | In-flight at start={_fmt(m.get("in_flight_at_start"))}')
        lines.append(
            f'- **Latency**: {_fmt(m.get("latency_s"), "s")} | **TTFT**: {_fmt(m.get("ttft_ms"), " ms")} | '
            f'**TPOT**: {_fmt(m.get("tpot_ms"), " ms")} | **Median ITL**: {_fmt(m.get("median_itl_ms"), " ms")}'
        )
        lines.append(
            f'- **Tokens**: prompt={m.get("prompt_tokens")}, cached={_fmt(m.get("cached_tokens"))} ({_fmt(m.get("cache_hit_pct"), "%")}), '
            f'uncached={_fmt(m.get("uncached_tokens"))}, '
            f'completion={m.get("completion_tokens")} (sse_chunks={_fmt(m.get("sse_chunks"))}, first_output={_fmt(m.get("first_output_type"))})'
        )
    if conv.get('request_body_summary'):
        lines.append(f'- **Request Params**: `{json.dumps(conv["request_body_summary"], ensure_ascii=False)}`')
    if data.get('repro'):
        rp = data['repro']
        lvl = str(rp.get('level') or 'l0').upper()
        if rp.get('line_count') and str(rp.get('level') or 'l0').lower() != 'l0':
            step_desc = f'{rp["line_count"]} steps (warmup={rp.get("warmup_count", 0)}, target={rp["target_message_count"]} msgs)'
        elif rp.get('has_warmup'):
            step_desc = f'warmup={rp["warmup_message_count"]} msgs, target={rp["target_message_count"]} msgs'
        else:
            step_desc = f'single-step target={rp["target_message_count"]} msgs'
        lines.append(f'- **KV Repro ({lvl}) Exported**: `{rp["output_path"]}` (mode={rp["mode"]}, {step_desc}, {rp["bytes"]} bytes)')

    if not data.get('show_content'):
        return '\n'.join(lines)

    lines.extend(['', f'## Turn Input & Output (mode={conv.get("mode")}, total_messages={_fmt(conv.get("total_messages"))})'])
    input_msgs = conv.get('input_messages')
    output_msg = conv.get('output_message')
    if (isinstance(input_msgs, list) and input_msgs) or isinstance(output_msg, dict):
        if isinstance(input_msgs, list):
            for idx, msg in enumerate(input_msgs, 1):
                role = msg.get('role', 'unknown') if isinstance(msg, dict) else 'unknown'
                label = f'Input ({role})' if len(input_msgs) == 1 else f'Input {idx} ({role})'
                lines.append(f'### {label}')
                if isinstance(msg, dict):
                    if msg.get('reasoning_content'):
                        lines.extend(['**Reasoning**:', '```text', str(msg['reasoning_content']), '```'])
                    if msg.get('content'):
                        lines.extend(['```text', str(msg['content']), '```'])
                    if msg.get('tool_calls'):
                        lines.extend(['**Tool Calls**:', '```json', json.dumps(msg['tool_calls'], ensure_ascii=False, indent=2), '```'])
        if isinstance(output_msg, dict):
            role = output_msg.get('role', 'assistant')
            lines.append(f'### Output ({role})')
            if output_msg.get('reasoning_content'):
                lines.extend(['**Reasoning**:', '```text', str(output_msg['reasoning_content']), '```'])
            if output_msg.get('content'):
                lines.extend(['```text', str(output_msg['content']), '```'])
            if output_msg.get('tool_calls'):
                lines.extend(['**Tool Calls**:', '```json', json.dumps(output_msg['tool_calls'], ensure_ascii=False, indent=2), '```'])
    else:
        if conv.get('prompt'):
            lines.extend(['### Input', '```text', str(conv['prompt']), '```'])
        if conv.get('reply'):
            lines.extend(['### Output', '```text', str(conv['reply']), '```'])
    return '\n'.join(lines)
