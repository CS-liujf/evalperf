"""Baseline-vs-Candidate 2-report performance comparison engine.

Mirrors ``evalscope/web/src/domain/perf/compareModel.ts`` so CLI/Agent comparisons
and the Web ``/perf-compare`` page report identical deltas, verdicts, and matched
run/trace alignments.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from evalscope.service import perf_archive
from evalscope.service.perf_archive import PerfArchiveError

from .diagnostics import (
    PerfAnalysisError,
    _build_trace_score_lookup,
    _extract_key_percentiles,
    _round_opt,
    _to_float,
    build_trace_identity_map,
    format_timestamp,
    resolve_report_ref,
    select_run_item,
    trace_identity_key,
    worst_sample_tier,
)

SKIP_SUMMARY_KEYS = frozenset({'concurrency', 'request_rate'})

CONFIG_LABELS: Dict[str, str] = {
    'dataset_path': 'Dataset Path',
    'parallel': 'Parallel',
    'number': 'Number',
    'rate': 'Request Rate',
    'max_output_tokens': 'Max Output Tokens',
    'min_output_tokens': 'Min Output Tokens',
    'max_prompt_length': 'Max Prompt Length',
    'min_prompt_length': 'Min Prompt Length',
}

VOLATILE_BASIC_KEYS = frozenset(
    {
        'Alias',
        'Total Requests',
        'Succeed Requests',
        'Failed Requests',
        'Success Rate',
        'Total Test Time',
        'Total Input Tokens',
        'Total Output Tokens',
        'Test Duration',
        'Time Taken',
        'Time Taken (s)',
    }
)

CROSS_RUN_PRIORITY_KEYS = (
    'request_throughput',
    'avg_latency',
    'p99_latency',
    'avg_ttft',
    'avg_tpot',
    'output_token_throughput',
    'input_token_throughput',
    'inline_accuracy',
    'success_rate',
)


def _is_input_only(detail: Dict[str, Any]) -> bool:
    return bool(detail.get('is_embedding')) or (detail.get('api_type') in ('systemone', 'autotrust'))


def _normalize_rate(rate: Optional[float]) -> float:
    return -1.0 if (rate is None or rate <= 0) else float(rate)


def _format_run_condition(parallel: int, rate: Optional[float]) -> str:
    p_text = 'Parallel INF' if parallel == -1 else f'Parallel {parallel}'
    r = _normalize_rate(rate)
    return f'{p_text} · {r:g} req/s' if r > 0 else p_text


def _compute_verdict(baseline: Optional[float], candidate: Optional[float], direction: str) -> str:
    if baseline is None or candidate is None:
        return 'incomputable'
    diff = candidate - baseline
    if direction == 'none' or abs(diff) < 1e-12:
        return 'neutral'
    if direction == 'higher_is_better':
        return 'improvement' if diff > 0 else 'regression'
    return 'improvement' if diff < 0 else 'regression'


def _pct_delta(baseline: Optional[float], candidate: Optional[float]) -> Optional[float]:
    if baseline is None or candidate is None:
        return None
    if abs(baseline) < 1e-12:
        return 0.0 if abs(candidate) < 1e-12 else None
    val = round(((candidate - baseline) / abs(baseline)) * 100.0, 2)
    return 0.0 if val == 0 else val


def _is_percentile_deemphasized(tier: str, key_or_label: str) -> bool:
    lower = key_or_label.lower()
    level: Optional[int] = None
    for lv in (99, 95, 90):
        if f'p{lv}' in lower or f'p {lv}' in lower or f'{lv}%' in lower:
            level = lv
            break
    if level is None:
        return False
    if tier == 'critical':
        return True
    if tier == 'warn':
        return level >= 95
    return False


def _normalize_config_map(detail: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    out['Model'] = str(detail.get('model') or '—')
    out['Dataset'] = str(detail.get('dataset') or '—')
    out['API Type'] = str(detail.get('api_type') or '—')

    basic = detail.get('basic_info') or {}
    if basic.get('Provider'):
        out['Provider'] = str(basic['Provider'])
    if basic.get('Protocol'):
        out['Protocol'] = str(basic['Protocol'])
    endpoint = str(basic.get('Endpoint') or basic.get('API Host') or '').strip()
    if endpoint:
        out['Endpoint'] = endpoint

    for k, v in basic.items():
        if k in VOLATILE_BASIC_KEYS or k in out or k in ('Model Name', 'API Host', 'API URL'):
            continue
        if v is not None and str(v).strip():
            out[k] = str(v)

    for k, raw in (detail.get('configuration') or {}).items():
        if k in ('api', 'dataset'):
            continue
        label = CONFIG_LABELS.get(k, k)
        val = str(raw if raw is not None else '').strip()
        if k == 'rate' and val:
            parts = [p.strip() for p in val.split(',') if p.strip()]
            try:
                if parts and all(float(p) == -1 for p in parts):
                    val = 'Closed loop'
            except ValueError:
                pass
        if val:
            out[label] = val

    return out


def _build_config_diff(baseline: Dict[str, Any], candidate: Dict[str, Any]) -> List[Dict[str, Any]]:
    b_map = _normalize_config_map(baseline)
    c_map = _normalize_config_map(candidate)
    keys = list(dict.fromkeys([*b_map.keys(), *c_map.keys()]))
    rows: List[Dict[str, Any]] = []
    for k in keys:
        bv = b_map.get(k, '')
        cv = c_map.get(k, '')
        rows.append({'key': k, 'baseline': bv or '—', 'candidate': cv or '—', 'differs': bv != cv})
    return rows


def _match_run_pairs(
    b_runs: Sequence[Dict[str, Any]],
    c_runs: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    if not b_runs or not c_runs:
        return {'pairs': [], 'no_shared_multi_runs': False, 'unmatched_count': len(b_runs) + len(c_runs)}

    if len(b_runs) == 1 and len(c_runs) == 1:
        b, c = b_runs[0], c_runs[0]
        same = b['parallel'] == c['parallel'] and _normalize_rate(b.get('rate')) == _normalize_rate(c.get('rate'))
        b_badge = _format_run_condition(b['parallel'], b.get('rate'))
        c_badge = _format_run_condition(c['parallel'], c.get('rate'))
        badge = b_badge if same else f'B: {b_badge} vs C: {c_badge}'
        return {
            'pairs': [
                {
                    'key': f"p{b['parallel']}_r{_normalize_rate(b.get('rate')):g}",
                    'badge': badge,
                    'baseline_idx': 0,
                    'candidate_idx': 0,
                    'baseline_dir': b['dir_name'],
                    'candidate_dir': c['dir_name'],
                    'exact_match': same,
                }
            ],
            'no_shared_multi_runs': False,
            'unmatched_count': 0,
        }

    used_c: set[int] = set()
    pairs: List[Dict[str, Any]] = []
    for bi, b in enumerate(b_runs):
        b_rate = _normalize_rate(b.get('rate'))
        ci = next(
            (
                idx
                for idx, c in enumerate(c_runs)
                if idx not in used_c and c['parallel'] == b['parallel'] and _normalize_rate(c.get('rate')) == b_rate
            ),
            -1,
        )
        if ci < 0:
            continue
        used_c.add(ci)
        c = c_runs[ci]
        pairs.append(
            {
                'key': f"p{b['parallel']}_r{b_rate:g}",
                'badge': _format_run_condition(b['parallel'], b.get('rate')),
                'baseline_idx': bi,
                'candidate_idx': ci,
                'baseline_dir': b['dir_name'],
                'candidate_dir': c['dir_name'],
                'exact_match': True,
            }
        )

    pairs.sort(
        key=lambda p: (
            math.inf if b_runs[p['baseline_idx']]['parallel'] == -1 else b_runs[p['baseline_idx']]['parallel'],
            _normalize_rate(b_runs[p['baseline_idx']].get('rate')),
        )
    )
    unmatched = (len(b_runs) - len(pairs)) + (len(c_runs) - len(pairs))
    return {'pairs': pairs, 'no_shared_multi_runs': len(pairs) == 0, 'unmatched_count': unmatched}


def _make_delta_row(
    key: str,
    label: str,
    group: str,
    b_val: Optional[float],
    c_val: Optional[float],
    direction: str,
    *,
    unit: Optional[str] = None,
    precision: int = 2,
    sample_counts: Optional[Tuple[Optional[int], Optional[int]]] = None,
    de_emphasized: bool = False,
) -> Dict[str, Any]:
    abs_delta = round(c_val - b_val, precision) if (b_val is not None and c_val is not None) else None
    if abs_delta == 0:
        abs_delta = 0.0
    return {
        'key': key,
        'label': label,
        'group': group,
        'baseline': _round_opt(b_val, precision),
        'candidate': _round_opt(c_val, precision),
        'abs_delta': abs_delta,
        'pct_delta': _pct_delta(b_val, c_val),
        'unit': unit,
        'direction': direction,
        'verdict': _compute_verdict(b_val, c_val, direction),
        'sample_counts': {'baseline': sample_counts[0], 'candidate': sample_counts[1]} if sample_counts else None,
        'de_emphasized': de_emphasized,
    }


def _build_core_deltas(
    b_detail: Dict[str, Any],
    c_detail: Dict[str, Any],
    b_idx: int,
    c_idx: int,
    *,
    exclude_inline_accuracy: bool,
) -> List[Dict[str, Any]]:
    b_rows = b_detail.get('summary_rows') or []
    c_rows = c_detail.get('summary_rows') or []
    b_row = b_rows[b_idx] if b_idx < len(b_rows) else (b_rows[0] if b_rows else {'values': {}, 'sample_counts': {}})
    c_row = c_rows[c_idx] if c_idx < len(c_rows) else (c_rows[0] if c_rows else {'values': {}, 'sample_counts': {}})

    cols: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for col in [*(b_detail.get('summary_columns') or []), *(c_detail.get('summary_columns') or [])]:
        key = col['key']
        if key in SKIP_SUMMARY_KEYS or key in seen:
            continue
        if exclude_inline_accuracy and key == 'inline_accuracy':
            continue
        seen.add(key)
        cols.append(col)

    out: List[Dict[str, Any]] = []
    for col in cols:
        key = col['key']
        sem = col.get('semantics') or {}
        mult = float(sem.get('display_multiplier') or 1.0)
        prec = int(sem.get('display_precision') if sem.get('display_precision') is not None else 2)
        unit = sem.get('display_unit')
        direction = sem.get('direction') or 'none'
        if direction not in ('higher_is_better', 'lower_is_better'):
            direction = 'none'

        b_raw = _to_float((b_row.get('values') or {}).get(key))
        c_raw = _to_float((c_row.get('values') or {}).get(key))
        if b_raw is None and c_raw is None:
            continue
        b_disp = b_raw * mult if b_raw is not None else None
        c_disp = c_raw * mult if c_raw is not None else None

        b_cnt = (b_row.get('sample_counts') or {}).get(key)
        c_cnt = (c_row.get('sample_counts') or {}).get(key)
        valid_cnts = [int(n) for n in (b_cnt, c_cnt) if isinstance(n, (int, float))]
        tier = worst_sample_tier(valid_cnts) if valid_cnts else 'ok'

        out.append(
            _make_delta_row(
                f'core:{key}',
                col['label'],
                'core',
                b_disp,
                c_disp,
                direction,
                unit=unit,
                precision=prec,
                sample_counts=(
                    int(b_cnt) if isinstance(b_cnt, (int, float)) else None,
                    int(c_cnt) if isinstance(c_cnt, (int, float)) else None,
                ),
                de_emphasized=_is_percentile_deemphasized(tier, f'{key} {col["label"]}'),
            )
        )
    return out


def _build_workload_deltas(
    b_rows: Optional[Sequence[Dict[str, Any]]],
    c_rows: Optional[Sequence[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    if not b_rows and not c_rows:
        return []
    b_map = {r['metric']: r for r in (b_rows or []) if isinstance(r, dict) and 'metric' in r}
    c_map = {r['metric']: r for r in (c_rows or []) if isinstance(r, dict) and 'metric' in r}
    metrics = list(dict.fromkeys([*b_map.keys(), *c_map.keys()]))
    out: List[Dict[str, Any]] = []
    for metric in metrics:
        b = b_map.get(metric) or {}
        c = c_map.get(metric) or {}
        for field, suffix in (('overall', 'Overall'), ('steady_state', 'Steady State')):
            bv = _to_float(b.get(field))
            cv = _to_float(c.get(field))
            if bv is None and cv is None:
                continue
            out.append(
                _make_delta_row(
                    f'workload:{metric}:{field}',
                    f'{metric} ({suffix})',
                    'workload',
                    bv,
                    cv,
                    'higher_is_better',
                    precision=2,
                )
            )
    return out


def _build_inline_deltas(
    b_inline: Optional[Dict[str, Any]],
    c_inline: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not b_inline and not c_inline:
        return []
    specs = [
        ('semantic_score', 'Semantic Score', lambda r: _to_float(r.get('semantic_score')), 100.0, 2, '%', 'higher_is_better'),
        ('raw_iou', 'Raw IoU', lambda r: _to_float(r.get('score')), 100.0, 2, '%', 'higher_is_better'),
        ('tool_call_valid', 'Tool-Call Valid', lambda r: _to_float(r.get('tool_call_validity_rate')), 100.0, 1, '%', 'higher_is_better'),
        ('mean_osl', 'Mean OSL', lambda r: _to_float((r.get('osl') or {}).get('mean_completion_tokens')), 1.0, 1, 'tok', 'none'),
        (
            'osl_ratio',
            'Output / GT Ratio',
            lambda r: _to_float((r.get('osl') or {}).get('token_length_ratio') or (r.get('osl') or {}).get('char_length_ratio')),
            1.0,
            2,
            'x',
            'none',
        ),
    ]
    b_scored = (b_inline or {}).get('turns', {}).get('scored')
    c_scored = (c_inline or {}).get('turns', {}).get('scored')
    out: List[Dict[str, Any]] = []
    for key, label, pick, scale, prec, unit, direction in specs:
        br = pick(b_inline) if b_inline else None
        cr = pick(c_inline) if c_inline else None
        if br is None and cr is None:
            continue
        out.append(
            _make_delta_row(
                f'inline:{key}',
                label,
                'inline_accuracy',
                br * scale if br is not None else None,
                cr * scale if cr is not None else None,
                direction,
                unit=unit,
                precision=prec,
                sample_counts=(
                    int(b_scored) if isinstance(b_scored, (int, float)) else None,
                    int(c_scored) if isinstance(c_scored, (int, float)) else None,
                ),
            )
        )
    return out


def _build_percentile_deltas(b_run_obj: Any, c_run_obj: Any, input_only: bool, sample_tier: str) -> List[Dict[str, Any]]:
    b_pct = {r['percentile']: r for r in _extract_key_percentiles(b_run_obj)}
    c_pct = {r['percentile']: r for r in _extract_key_percentiles(c_run_obj)}
    fields = [('latency_s', 'Latency', 's', 3)]
    if not input_only:
        fields.extend([('ttft_ms', 'TTFT', 'ms', 1), ('tpot_ms', 'TPOT', 'ms', 2)])
    out: List[Dict[str, Any]] = []
    for pct in ('50%', '90%', '95%', '99%'):
        br = b_pct.get(pct) or {}
        cr = c_pct.get(pct) or {}
        for field, name, unit, prec in fields:
            bv = _to_float(br.get(field))
            cv = _to_float(cr.get(field))
            if bv is None and cv is None:
                continue
            label = f'P{pct.rstrip("%")} {name}'
            out.append(
                _make_delta_row(
                    f'pct:{pct}:{field}',
                    label,
                    'percentiles',
                    bv,
                    cv,
                    'lower_is_better',
                    unit=unit,
                    precision=prec,
                    de_emphasized=_is_percentile_deemphasized(sample_tier, pct),
                )
            )
    return out


def _match_traces_comparison(
    b_traces: Sequence[Dict[str, Any]],
    c_traces: Sequence[Dict[str, Any]],
    b_inline: Optional[Dict[str, Any]],
    c_inline: Optional[Dict[str, Any]],
    top_k: int,
) -> Optional[Dict[str, Any]]:
    if not b_traces or not c_traces:
        return None
    b_ids = build_trace_identity_map(b_traces)
    c_ids = build_trace_identity_map(c_traces)
    c_by_key: Dict[str, Dict[str, Any]] = {}
    for tr in c_traces:
        tid = str(tr.get('trace_id') or '')
        if tid not in c_ids:
            continue
        key = trace_identity_key(*c_ids[tid])
        c_by_key.setdefault(key, tr)

    b_sem_e, b_sem_f, b_raw_e, b_raw_f = _build_trace_score_lookup(b_inline)
    c_sem_e, c_sem_f, c_raw_e, c_raw_f = _build_trace_score_lookup(c_inline)

    matched: List[Dict[str, Any]] = []
    for b_tr in b_traces:
        tid = str(b_tr.get('trace_id') or '')
        if tid not in b_ids:
            continue
        conv_id, rep = b_ids[tid]
        key = trace_identity_key(conv_id, rep)
        c_tr = c_by_key.get(key)
        if not c_tr:
            continue

        b_sem = b_sem_e.get(key, b_sem_f.get(conv_id))
        c_sem = c_sem_e.get(key, c_sem_f.get(conv_id))
        b_raw = b_raw_e.get(key, b_raw_f.get(conv_id))
        c_raw = c_raw_e.get(key, c_raw_f.get(conv_id))

        matched.append(
            {
                'display_name': f'{conv_id} #{rep}' if rep > 1 else conv_id,
                'conversation_id': conv_id,
                'repeat': rep,
                'baseline_trace_id': tid,
                'candidate_trace_id': c_tr.get('trace_id'),
                'baseline_turns': b_tr.get('turn_count'),
                'candidate_turns': c_tr.get('turn_count'),
                'latency_s': _make_delta_row(
                    'latency', 'Trace Latency', 'trace', _to_float(b_tr.get('trace_latency_s')), _to_float(c_tr.get('trace_latency_s')), 'lower_is_better', unit='s', precision=2
                ),
                'first_ttft_ms': _make_delta_row(
                    'first_ttft', 'First TTFT', 'trace', _to_float(b_tr.get('first_turn_ttft_ms')), _to_float(c_tr.get('first_turn_ttft_ms')), 'lower_is_better', unit='ms', precision=1
                ),
                'avg_ttft_ms': _make_delta_row(
                    'avg_ttft', 'Avg TTFT', 'trace', _to_float(b_tr.get('avg_ttft_ms')), _to_float(c_tr.get('avg_ttft_ms')), 'lower_is_better', unit='ms', precision=1
                ),
                'avg_tpot_ms': _make_delta_row(
                    'avg_tpot', 'Avg TPOT', 'trace', _to_float(b_tr.get('avg_tpot_ms')), _to_float(c_tr.get('avg_tpot_ms')), 'lower_is_better', unit='ms', precision=2
                ),
                'cache_hit_pct': _make_delta_row(
                    'cache_hit', 'Cache Hit', 'trace', _to_float(b_tr.get('cache_hit_rate')), _to_float(c_tr.get('cache_hit_rate')), 'higher_is_better', unit='%', precision=1
                ),
                'semantic_score_pct': _make_delta_row(
                    'semantic_score', 'Semantic Score', 'trace', b_sem, c_sem, 'higher_is_better', unit='%', precision=1
                ),
                'raw_iou_pct': _make_delta_row(
                    'raw_iou', 'Raw IoU', 'trace', b_raw, c_raw, 'higher_is_better', unit='%', precision=1
                ),
            }
        )

    if not matched:
        return {
            'matched_count': 0,
            'unmatched_baseline': len(b_traces),
            'unmatched_candidate': len(c_traces),
            'rows': [],
        }

    # Sort rows by largest latency regression (pct_delta desc)
    by_lat = sorted(
        matched,
        key=lambda r: (r['latency_s']['pct_delta'] if r['latency_s']['pct_delta'] is not None else -1e9),
        reverse=True,
    )
    by_acc = sorted(
        [r for r in matched if r['semantic_score_pct']['abs_delta'] is not None or r['raw_iou_pct']['abs_delta'] is not None],
        key=lambda r: abs(
            r['semantic_score_pct']['abs_delta']
            if r['semantic_score_pct']['abs_delta'] is not None
            else (r['raw_iou_pct']['abs_delta'] or 0.0)
        ),
        reverse=True,
    )

    return {
        'matched_count': len(matched),
        'unmatched_baseline': max(0, len(b_traces) - len(matched)),
        'unmatched_candidate': max(0, len(c_traces) - len(matched)),
        'top_latency_changes': by_lat[:top_k],
        'top_accuracy_changes': by_acc[:top_k],
    }


def _build_cross_run_summary(
    b_detail: Dict[str, Any],
    c_detail: Dict[str, Any],
    pairs: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    col_map: Dict[str, Dict[str, Any]] = {}
    for col in [*(b_detail.get('summary_columns') or []), *(c_detail.get('summary_columns') or [])]:
        col_map.setdefault(col['key'], col)
    cols = [col_map[k] for k in CROSS_RUN_PRIORITY_KEYS if k in col_map]

    rows: List[Dict[str, Any]] = []
    for pair in pairs:
        b_row = (b_detail.get('summary_rows') or [])[pair['baseline_idx']]
        c_row = (c_detail.get('summary_rows') or [])[pair['candidate_idx']]
        metrics: Dict[str, Any] = {}
        for col in cols:
            key = col['key']
            sem = col.get('semantics') or {}
            mult = float(sem.get('display_multiplier') or 1.0)
            prec = int(sem.get('display_precision') if sem.get('display_precision') is not None else 2)
            direction = sem.get('direction') or 'none'
            bv = _to_float((b_row.get('values') or {}).get(key))
            cv = _to_float((c_row.get('values') or {}).get(key))
            if bv is None and cv is None:
                continue
            metrics[key] = {
                'label': col['label'],
                'baseline': _round_opt(bv * mult, prec) if bv is not None else None,
                'candidate': _round_opt(cv * mult, prec) if cv is not None else None,
                'pct_delta': _pct_delta(bv, cv),
                'verdict': _compute_verdict(bv, cv, direction if direction in ('higher_is_better', 'lower_is_better') else 'none'),
            }
        rows.append({'badge': pair['badge'], 'baseline_dir': pair['baseline_dir'], 'candidate_dir': pair['candidate_dir'], 'metrics': metrics})
    return rows


def compare_reports(
    root: str,
    baseline_ref: str,
    candidate_ref: str,
    *,
    run_name: Optional[str] = None,
    top_k: int = 5,
) -> Dict[str, Any]:
    """Compare two perf reports (Baseline vs. Candidate) with exact Web Compare parity."""
    top_k = max(1, min(int(top_k), 25))
    b_root, b_rel = resolve_report_ref(root, baseline_ref)
    c_root, c_rel = resolve_report_ref(root, candidate_ref)

    try:
        b_detail = perf_archive.build_run_detail(b_root, b_rel)
        c_detail = perf_archive.build_run_detail(c_root, c_rel)
        b_runs = perf_archive.list_run_items(b_root, b_rel)
        c_runs = perf_archive.list_run_items(c_root, c_rel)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    b_dir = perf_archive.resolve_run_dir(b_root, b_rel)
    c_dir = perf_archive.resolve_run_dir(c_root, c_rel)
    assert b_dir is not None and c_dir is not None
    b_loaded = {r.dir_name: r for r in perf_archive._load_runs(b_dir, with_requests=False)}
    c_loaded = {r.dir_name: r for r in perf_archive._load_runs(c_dir, with_requests=False)}

    config_diff = _build_config_diff(b_detail, c_detail)
    diff_rows = [r for r in config_diff if r['differs']]

    pairing = _match_run_pairs(b_runs, c_runs)
    pairs = pairing['pairs']
    if run_name and pairs:
        # Filter pairs by matching baseline dir_name or shorthand
        chosen_b = {r['dir_name'] for r in select_run_item(b_runs, run_name, require_single=False)}
        filtered_pairs = [p for p in pairs if p['baseline_dir'] in chosen_b or p['candidate_dir'] in chosen_b]
        if not filtered_pairs:
            avail = ', '.join(p['baseline_dir'] for p in pairs)
            raise PerfAnalysisError(f'Matched run "{run_name}" not found. Matched runs: {avail}')
        selected_pairs = filtered_pairs
    else:
        selected_pairs = pairs

    b_input_only = _is_input_only(b_detail)
    c_input_only = _is_input_only(c_detail)
    mode_conflict = b_input_only != c_input_only
    mismatch_reasons: List[str] = []
    if b_detail.get('dataset') != c_detail.get('dataset'):
        mismatch_reasons.append(f"Dataset differs ({b_detail.get('dataset')} vs {c_detail.get('dataset')})")
    if b_detail.get('api_type') != c_detail.get('api_type'):
        mismatch_reasons.append(f"API type differs ({b_detail.get('api_type')} vs {c_detail.get('api_type')})")

    matched_runs_out: List[Dict[str, Any]] = []
    highlights: List[Dict[str, Any]] = []

    for pair in selected_pairs:
        bi, ci = pair['baseline_idx'], pair['candidate_idx']
        b_item, c_item = b_runs[bi], c_runs[ci]
        if b_item['parallel'] != c_item['parallel']:
            mismatch_reasons.append(f"Parallel differs ({b_item['parallel']} vs {c_item['parallel']})")

        b_metrics = (
            perf_archive.list_request_metrics(b_root, b_rel, b_item['dir_name'])
            if b_item.get('has_requests')
            else {}
        )
        c_metrics = (
            perf_archive.list_request_metrics(c_root, c_rel, c_item['dir_name'])
            if c_item.get('has_requests')
            else {}
        )
        b_inline = (
            perf_archive.load_inline_accuracy(b_root, b_rel, b_item['dir_name'])
            if b_item.get('has_inline_accuracy')
            else None
        )
        c_inline = (
            perf_archive.load_inline_accuracy(c_root, c_rel, c_item['dir_name'])
            if c_item.get('has_inline_accuracy')
            else None
        )

        sample_tier = worst_sample_tier([int(b_item['total_requests']), int(c_item['total_requests'])])
        has_inline = bool(b_inline or c_inline)
        core_deltas = _build_core_deltas(b_detail, c_detail, bi, ci, exclude_inline_accuracy=has_inline)
        workload_deltas = _build_workload_deltas(
            b_metrics.get('workload_throughput'), c_metrics.get('workload_throughput')
        )
        inline_deltas = _build_inline_deltas(b_inline, c_inline)
        pct_deltas = (
            []
            if mode_conflict
            else _build_percentile_deltas(
                b_loaded.get(b_item['dir_name']),
                c_loaded.get(c_item['dir_name']),
                b_input_only,
                sample_tier,
            )
        )
        matched_traces = _match_traces_comparison(
            b_metrics.get('traces') or [],
            c_metrics.get('traces') or [],
            b_inline,
            c_inline,
            top_k,
        )

        # Surface notable improvements / regressions (>= 3% change and not de-emphasized)
        for row in [*core_deltas, *workload_deltas, *inline_deltas]:
            pct = row.get('pct_delta')
            if row.get('de_emphasized') or pct is None or row['verdict'] not in ('improvement', 'regression'):
                continue
            if abs(pct) >= 3.0:
                highlights.append(
                    {
                        'run': pair['badge'],
                        'metric': row['label'],
                        'verdict': row['verdict'],
                        'baseline': row['baseline'],
                        'candidate': row['candidate'],
                        'unit': row.get('unit'),
                        'pct_delta': pct,
                    }
                )

        matched_runs_out.append(
            {
                'badge': pair['badge'],
                'baseline_dir': b_item['dir_name'],
                'candidate_dir': c_item['dir_name'],
                'exact_match': pair['exact_match'],
                'baseline_requests': b_item['total_requests'],
                'candidate_requests': c_item['total_requests'],
                'sample_tier': sample_tier,
                'core_deltas': core_deltas,
                'workload_deltas': workload_deltas,
                'inline_accuracy_deltas': inline_deltas,
                'percentile_deltas': pct_deltas,
                'matched_traces': matched_traces,
            }
        )

    highlights.sort(key=lambda h: abs(float(h['pct_delta'])), reverse=True)

    return {
        'baseline': {
            'path': b_rel,
            'abs_path': b_dir,
            'alias': b_detail.get('alias'),
            'description': b_detail.get('description'),
            'model': b_detail.get('model'),
            'dataset': b_detail.get('dataset'),
            'created_at': format_timestamp(b_detail.get('generated_at')),
            'num_runs': len(b_runs),
        },
        'candidate': {
            'path': c_rel,
            'abs_path': c_dir,
            'alias': c_detail.get('alias'),
            'description': c_detail.get('description'),
            'model': c_detail.get('model'),
            'dataset': c_detail.get('dataset'),
            'created_at': format_timestamp(c_detail.get('generated_at')),
            'num_runs': len(c_runs),
        },
        'alerts': {
            'mode_conflict': mode_conflict,
            'mismatch_reasons': list(dict.fromkeys(mismatch_reasons)),
            'unmatched_runs': pairing['unmatched_count'],
            'no_shared_multi_runs': pairing['no_shared_multi_runs'],
        },
        'config_diff': {
            'diff_count': len(diff_rows),
            'differences': diff_rows,
            'all': config_diff,
        },
        'cross_run_summary': _build_cross_run_summary(b_detail, c_detail, pairs) if len(pairs) > 1 else [],
        'highlights': highlights[:10],
        'matched_runs': matched_runs_out,
    }
