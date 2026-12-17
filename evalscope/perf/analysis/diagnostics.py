"""Core performance report diagnostics for EvalPerf.

Read-only, HTTP-free analysis layer built on top of ``evalscope.service.perf_archive``.
Produces compact, high-signal structured summaries (with drill-down anchors) designed
for Coding Agents and CLI workflows, keeping exact parity with the Web dashboard's
metric definitions.
"""

from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from evalscope.service import perf_archive
from evalscope.service.perf_archive import PerfArchiveError

CRITICAL_SAMPLE_THRESHOLD = 30
WARN_SAMPLE_THRESHOLD = 100
_LATEST_RE = re.compile(r'^latest(?:~(\d+))?$')
_PARALLEL_SHORT_RE = re.compile(r'^(?:p|parallel[=_]?)(-?\d+)$', re.IGNORECASE)


class PerfAnalysisError(Exception):
    """Domain error raised when a report, run, or drill-down target cannot be analyzed."""


def _is_finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _to_float(value: Any) -> Optional[float]:
    return float(value) if _is_finite(value) else None


def _round_opt(value: Optional[float], digits: int = 2) -> Optional[float]:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _percentile(values: Sequence[float], p: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (p / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)


def classify_sample_size(n: Optional[int]) -> str:
    if n is None or n < CRITICAL_SAMPLE_THRESHOLD:
        return 'critical'
    if n < WARN_SAMPLE_THRESHOLD:
        return 'warn'
    return 'ok'


def worst_sample_tier(counts: Sequence[int]) -> str:
    rank = {'ok': 0, 'warn': 1, 'critical': 2}
    worst = 'ok'
    for n in counts:
        tier = classify_sample_size(n)
        if rank[tier] > rank[worst]:
            worst = tier
    return worst


def format_timestamp(raw: Optional[str]) -> str:
    text = (raw or '').strip()
    if not text:
        return '—'
    parts = text.split('T', 1)
    if len(parts) == 2:
        return f'{parts[0]} {parts[1][:8]}'
    return text


def build_trace_identity_map(traces: Sequence[Dict[str, Any]]) -> Dict[str, Tuple[str, int]]:
    """Map each ``trace_id`` to ``(conversation_id, 1-based repeat)``, matching ``traceMatch.ts``."""
    seen: Dict[str, int] = {}
    out: Dict[str, Tuple[str, int]] = {}
    for trace in traces:
        tid = str(trace.get('trace_id') or '')
        if not tid:
            continue
        conv_id = str(trace.get('conversation_id') or tid)
        repeat = seen.get(conv_id, 0) + 1
        seen[conv_id] = repeat
        out[tid] = (conv_id, repeat)
    return out


def trace_identity_key(conversation_id: str, repeat: Optional[int] = None) -> str:
    return f'{conversation_id}::{repeat if repeat else 1}'


def compute_inflight_at_start(requests: Sequence[Dict[str, Any]]) -> List[Optional[int]]:
    """Sweep-line in-flight request count at each request's start time (mirrors ``multiTraceCharts.ts``)."""
    events: List[Tuple[float, int]] = []
    has_timing = False
    for r in requests:
        start = _to_float(r.get('start_offset_s'))
        if start is None:
            continue
        end = _to_float(r.get('completed_offset_s'))
        if end is None:
            end = start + max(_to_float(r.get('latency_s')) or 0.0, 0.0)
        if end <= start:
            continue
        has_timing = True
        events.append((start, 1))
        events.append((end, -1))
    if not has_timing:
        return [None] * len(requests)

    # Process completions before starts at identical timestamps to avoid double-counting instant handoffs.
    events.sort(key=lambda item: (item[0], item[1]))
    queries = sorted(
        ((idx, float(r['start_offset_s'])) for idx, r in enumerate(requests) if _to_float(r.get('start_offset_s')) is not None),
        key=lambda item: item[1],
    )
    out: List[Optional[int]] = [None] * len(requests)
    active = 0
    cursor = 0
    for idx, t in queries:
        while cursor < len(events) and events[cursor][0] <= t:
            active += events[cursor][1]
            cursor += 1
        out[idx] = max(1, active)
    return out


def resolve_report_ref(root: str, ref: str) -> Tuple[str, str]:
    """Resolve a flexible report reference into ``(root_dir, rel_path)``.

    Supported forms:
    - ``latest`` / ``latest~N`` (0-based offset from newest report under *root*)
    - Exact relative path under *root* (e.g. ``20261214_153454_perf/qwen3.8-27b-fp8``)
    - Parent task directory name under *root* (e.g. ``20261214_153454_perf``) when it has one perf child
    - Direct filesystem path (absolute or relative) to a perf run directory or its parent task directory
    - Exact report alias (when unique under *root*)
    """
    ref_clean = (ref or '').strip()
    if not ref_clean:
        raise PerfAnalysisError('Report reference is required.')

    root_abs = os.path.abspath(root)

    # 1. latest / latest~N
    m_latest = _LATEST_RE.match(ref_clean)
    if m_latest:
        offset = int(m_latest.group(1) or 0)
        if not os.path.isdir(root_abs):
            raise PerfAnalysisError(f'Outputs directory does not exist: {root_abs}')
        summaries = perf_archive.list_run_summaries(root_abs)
        if not summaries:
            raise PerfAnalysisError(f'No performance reports found under: {root_abs}')
        if offset >= len(summaries):
            raise PerfAnalysisError(
                f'Report reference "{ref_clean}" out of range: only {len(summaries)} report(s) under {root_abs}.'
            )
        return root_abs, summaries[offset]['path']

    # 2. Direct filesystem path (either a perf run dir or its parent containing one perf run dir)
    direct = os.path.abspath(ref_clean)
    if os.path.isdir(direct):
        if perf_archive.is_run_dir(direct):
            return os.path.dirname(direct), os.path.basename(direct)
        nested = perf_archive.scan_perf_runs(direct)
        if len(nested) == 1:
            return direct, nested[0]

    # 3. Relative path under root
    if os.path.isdir(root_abs):
        rel_norm = ref_clean.replace('\\', '/').strip('/')
        if perf_archive.resolve_run_dir(root_abs, rel_norm) is not None:
            candidate_abs = os.path.join(root_abs, rel_norm)
            if perf_archive.is_run_dir(candidate_abs):
                return root_abs, rel_norm
            nested = perf_archive.scan_perf_runs(candidate_abs)
            if len(nested) == 1:
                return root_abs, f'{rel_norm}/{nested[0]}'
            if len(nested) > 1:
                choices = ', '.join(f'{rel_norm}/{n}' for n in nested)
                raise PerfAnalysisError(f'Multiple perf reports under "{ref_clean}": {choices}')

        # 4. Exact alias or unambiguous path suffix/prefix match
        summaries = perf_archive.list_run_summaries(root_abs)
        alias_hits = [s for s in summaries if (s.get('alias') or '').strip() == ref_clean]
        if len(alias_hits) == 1:
            return root_abs, alias_hits[0]['path']
        if len(alias_hits) > 1:
            paths = ', '.join(s['path'] for s in alias_hits[:5])
            raise PerfAnalysisError(f'Ambiguous alias "{ref_clean}" matches multiple reports: {paths}')

        path_hits = [s for s in summaries if s['path'].startswith(rel_norm) or s['path'].endswith('/' + rel_norm)]
        if len(path_hits) == 1:
            return root_abs, path_hits[0]['path']
        if len(path_hits) > 1:
            paths = ', '.join(s['path'] for s in path_hits[:5])
            raise PerfAnalysisError(f'Ambiguous report reference "{ref_clean}" matches: {paths}')

    raise PerfAnalysisError(f'Performance report not found: "{ref_clean}" (root: {root_abs})')


def select_run_item(
    run_items: Sequence[Dict[str, Any]],
    run_filter: Optional[str],
    *,
    require_single: bool = True,
) -> List[Dict[str, Any]]:
    """Select one or more run items by exact ``dir_name`` or shorthand (e.g. ``p2``)."""
    if not run_items:
        raise PerfAnalysisError('No benchmark runs found in this report.')
    if not run_filter:
        if require_single and len(run_items) > 1:
            available = ', '.join(r['dir_name'] for r in run_items)
            raise PerfAnalysisError(f'Multiple runs exist ({available}). Please specify --run <dir_name>.')
        return list(run_items)

    needle = run_filter.strip()
    exact = [r for r in run_items if r['dir_name'] == needle]
    if exact:
        return exact

    m_par = _PARALLEL_SHORT_RE.match(needle)
    if m_par:
        target_p = int(m_par.group(1))
        matched = [r for r in run_items if r.get('parallel') == target_p]
        if len(matched) == 1 or (matched and not require_single):
            return matched
        if len(matched) > 1:
            choices = ', '.join(r['dir_name'] for r in matched)
            raise PerfAnalysisError(f'Ambiguous run "{run_filter}" matches: {choices}')

    partial = [r for r in run_items if needle.lower() in r['dir_name'].lower()]
    if len(partial) == 1:
        return partial
    available = ', '.join(r['dir_name'] for r in run_items)
    raise PerfAnalysisError(f'Run "{run_filter}" not found. Available runs: {available}')


def list_reports(
    root: str,
    *,
    limit: int = 20,
    model: Optional[str] = None,
    dataset: Optional[str] = None,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """List perf reports under *root*, sorted newest-first with ``latest~N`` handles."""
    root_abs = os.path.abspath(root)
    if not os.path.isdir(root_abs):
        raise PerfAnalysisError(f'Outputs directory does not exist: {root_abs}')

    all_runs = perf_archive.list_run_summaries(root_abs)
    indexed = []
    for idx, item in enumerate(all_runs):
        entry = dict(item)
        entry['ref'] = 'latest' if idx == 0 else f'latest~{idx}'
        entry['created_at'] = format_timestamp(item.get('timestamp'))
        indexed.append(entry)

    filtered = indexed
    if model:
        m_low = model.lower().strip()
        filtered = [r for r in filtered if m_low in (r.get('model') or '').lower()]
    if dataset:
        d_low = dataset.lower().strip()
        filtered = [r for r in filtered if d_low in (r.get('dataset') or '').lower()]
    if query:
        q_low = query.lower().strip()
        filtered = [
            r
            for r in filtered
            if any(
                q_low in str(r.get(field) or '').lower()
                for field in ('model', 'alias', 'description', 'path', 'dataset', 'api_type', 'api_host')
            )
        ]

    limited = filtered[: max(1, limit)] if limit and limit > 0 else filtered
    return {
        'root': root_abs,
        'total': len(all_runs),
        'matched': len(filtered),
        'reports': limited,
    }


def _ols_slope_and_r(xs: Sequence[float], ys: Sequence[float]) -> Tuple[Optional[float], Optional[float]]:
    """Ordinary least squares slope and Pearson correlation coefficient."""
    n = len(xs)
    if n < 3:
        return None, None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 1e-12:
        return None, None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    r = (sxy / math.sqrt(sxx * syy)) if syy > 1e-12 else 0.0
    return slope, r


def _bucket_stats(
    pairs: Sequence[Tuple[float, float]],
    edges: Sequence[Tuple[str, float, float]],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for label, lo, hi in edges:
        vals = [y for x, y in pairs if lo <= x < hi]
        if not vals:
            continue
        rows.append(
            {
                'bucket': label,
                'count': len(vals),
                'p50': _round_opt(_percentile(vals, 50), 2),
                'p90': _round_opt(_percentile(vals, 90), 2),
                'mean': _round_opt(sum(vals) / len(vals), 2),
            }
        )
    return rows


def _analyze_timeline_and_concurrency(
    requests: Sequence[Dict[str, Any]],
    traces: Sequence[Dict[str, Any]],
    target_parallel: Optional[int],
    input_only: bool,
) -> Optional[Dict[str, Any]]:
    """Compute physical-phase wall-clock summary matching ``wallClockTimelineSpec``."""
    intervals: List[Tuple[float, float, Dict[str, Any]]] = []
    max_end = 0.0
    for r in requests:
        start = _to_float(r.get('start_offset_s'))
        if start is None:
            continue
        end = _to_float(r.get('completed_offset_s'))
        if end is None:
            end = start + max(_to_float(r.get('latency_s')) or 0.0, 0.0)
        end = max(start, end)
        if end > max_end:
            max_end = end
        intervals.append((start, end, r))

    if len(intervals) < 2 or max_end <= 0:
        return None

    bucket_count = min(48, max(10, round(math.sqrt(len(intervals)) * 3)))
    dt = max_end / bucket_count

    bucket_comp_tokens = [0.0] * bucket_count
    bucket_prefills: List[List[Dict[str, Any]]] = [[] for _ in range(bucket_count)]
    bucket_tpots: List[List[float]] = [[] for _ in range(bucket_count)]

    total_active_request_time = 0.0
    for start, end, r in intervals:
        total_active_request_time += max(0.0, end - start)
        ttft_ms = _to_float(r.get('ttft_ms'))
        ttft_s = (ttft_ms / 1000.0) if (ttft_ms is not None and ttft_ms > 0) else 0.0
        decode_start = min(start + ttft_s, end)
        decode_end = end
        decode_dur = decode_end - decode_start

        prefill_idx = min(bucket_count - 1, max(0, int(decode_start // dt)))
        bucket_prefills[prefill_idx].append(r)

        comp_tokens = int(r.get('completion_tokens') or 0)
        tpot_ms = _to_float(r.get('tpot_ms'))
        has_tpot = tpot_ms is not None and tpot_ms > 0
        if decode_dur <= 1e-6:
            idx = min(bucket_count - 1, max(0, int(decode_end // dt)))
            if comp_tokens > 0:
                bucket_comp_tokens[idx] += comp_tokens
            if has_tpot:
                bucket_tpots[idx].append(tpot_ms)  # type: ignore[arg-type]
            continue

        first_b = min(bucket_count - 1, max(0, int(decode_start // dt)))
        last_b = min(bucket_count - 1, max(0, int(decode_end // dt)))
        for b in range(first_b, last_b + 1):
            b0 = b * dt
            b1 = max((b + 1) * dt, decode_end) if b == bucket_count - 1 else (b + 1) * dt
            overlap = max(0.0, min(decode_end, b1) - max(decode_start, b0))
            if overlap > 0:
                if comp_tokens > 0:
                    bucket_comp_tokens[b] += comp_tokens * (overlap / decode_dur)
                if has_tpot:
                    bucket_tpots[b].append(tpot_ms)  # type: ignore[arg-type]

    peak_actives: List[int] = []
    comp_tps_list: List[float] = []
    cache_drop_windows: List[Dict[str, Any]] = []
    idle_windows = 0
    decode_only_windows = 0

    for b in range(bucket_count):
        t0 = b * dt
        t1 = (b + 1) * dt
        check_times = [t0] + [start for start, _, _ in intervals if t0 < start <= t1]
        peak_active = 0
        for ts in check_times:
            count = sum(1 for start, end, _ in intervals if start <= ts < end)
            if count > peak_active:
                peak_active = count
        peak_actives.append(peak_active)

        comp_tps = bucket_comp_tokens[b] / dt if dt > 0 else 0.0
        comp_tps_list.append(comp_tps)

        prefills = bucket_prefills[b]
        if not input_only and not prefills:
            if bucket_comp_tokens[b] > 0 or bucket_tpots[b]:
                decode_only_windows += 1
            elif peak_active == 0:
                idle_windows += 1
        elif prefills:
            new_prompt = 0
            tot_prompt = 0
            tot_cached = 0
            has_cached = False
            ttfts: List[float] = []
            for r in prefills:
                pt = int(r.get('prompt_tokens') or 0)
                ct = r.get('cached_tokens')
                uncached = max(pt - int(ct), 0) if ct is not None else pt
                new_prompt += uncached
                tot_prompt += pt
                if ct is not None:
                    tot_cached += int(ct)
                    has_cached = True
                tm = _to_float(r.get('ttft_ms'))
                if tm is not None:
                    ttfts.append(tm)
            if has_cached and tot_prompt > 0:
                hit_pct = (tot_cached / tot_prompt) * 100.0
                if hit_pct < 75.0:
                    cache_drop_windows.append(
                        {
                            'window_s': f'{round(t0, 1)}-{round(t1, 1)}',
                            'prefills': len(prefills),
                            'cache_hit_pct': round(hit_pct, 1),
                            'new_prompt_tok_s': round(new_prompt / dt, 1) if dt > 0 else 0.0,
                            'ttft_p50_ms': _round_opt(_percentile(ttfts, 50), 1),
                        }
                    )

    cache_drop_windows.sort(key=lambda w: (-w['new_prompt_tok_s'], w['cache_hit_pct']))

    peak_inflight = max(peak_actives) if peak_actives else 0
    avg_inflight = total_active_request_time / max_end if max_end > 0 else 0.0

    # Tail drain: contiguous buckets at the end of the run where peak_active < peak_inflight.
    tail_drain_s = 0.0
    if peak_inflight > 1:
        last_full_idx = max((i for i, v in enumerate(peak_actives) if v >= peak_inflight), default=-1)
        if 0 <= last_full_idx < bucket_count - 1:
            tail_drain_s = (bucket_count - 1 - last_full_idx) * dt

    # Worker balance (when worker_id is recorded on traces)
    worker_map: Dict[int, Dict[str, Any]] = {}
    for tr in traces:
        wid = tr.get('worker_id')
        if wid is None:
            continue
        w = worker_map.setdefault(
            int(wid),
            {
                'worker_id': int(wid),
                'trace_count': 0,
                'request_count': 0,
                'min_start_s': float('inf'),
                'max_end_s': 0.0,
                'sum_trace_latency_s': 0.0,
            },
        )
        w['trace_count'] += 1
        w['request_count'] += int(tr.get('turn_count') or 0)
        w['min_start_s'] = min(w['min_start_s'], float(tr.get('start_offset_s') or 0.0))
        w['max_end_s'] = max(w['max_end_s'], float(tr.get('completed_offset_s') or 0.0))
        w['sum_trace_latency_s'] += float(tr.get('trace_latency_s') or 0.0)

    workers: List[Dict[str, Any]] = []
    for wid in sorted(worker_map):
        w = worker_map[wid]
        span = max(0.0, w['max_end_s'] - (w['min_start_s'] if math.isfinite(w['min_start_s']) else 0.0))
        workers.append(
            {
                'worker_id': wid,
                'trace_count': w['trace_count'],
                'request_count': w['request_count'],
                'span_s': round(span, 2),
                'active_s': round(w['sum_trace_latency_s'], 2),
            }
        )

    imbalance_ratio: Optional[float] = None
    if len(workers) >= 2:
        spans = [w['span_s'] for w in workers if w['span_s'] > 0]
        if len(spans) >= 2 and min(spans) > 0:
            imbalance_ratio = round(max(spans) / min(spans), 2)

    utilization_pct = (
        round((avg_inflight / target_parallel) * 100.0, 1)
        if (target_parallel and target_parallel > 0)
        else None
    )

    return {
        'wall_duration_s': round(max_end, 2),
        'bucket_count': bucket_count,
        'bucket_dt_s': round(dt, 2),
        'target_parallel': target_parallel,
        'peak_inflight': peak_inflight,
        'avg_inflight': round(avg_inflight, 2),
        'utilization_pct': utilization_pct,
        'tail_drain_s': round(tail_drain_s, 2),
        'tail_drain_pct': round((tail_drain_s / max_end) * 100.0, 1) if max_end > 0 else 0.0,
        'idle_windows': idle_windows,
        'decode_only_windows': decode_only_windows,
        'peak_completion_tok_s': round(max(comp_tps_list), 1) if comp_tps_list else 0.0,
        'avg_completion_tok_s': round(sum(bucket_comp_tokens) / max_end, 1) if max_end > 0 else 0.0,
        'cache_drop_windows': cache_drop_windows[:5],
        'workers': workers,
        'worker_imbalance_ratio': imbalance_ratio,
    }


def _analyze_prefill_and_cache(
    requests: Sequence[Dict[str, Any]],
    has_cached_tokens: bool,
) -> Dict[str, Any]:
    ttft_pairs: List[Tuple[float, float]] = []
    turn1_ttfts: List[float] = []
    warm_ttfts: List[float] = []
    total_prompt = 0
    total_cached = 0
    warm_prompt = 0
    warm_cached = 0

    for r in requests:
        if not r.get('success'):
            continue
        pt = int(r.get('prompt_tokens') or 0)
        ct = r.get('cached_tokens')
        ttft = _to_float(r.get('ttft_ms'))
        turn = r.get('turn_index')

        if has_cached_tokens and ct is not None:
            total_prompt += pt
            total_cached += int(ct)
            if turn is not None and turn >= 2:
                warm_prompt += pt
                warm_cached += int(ct)
            x_val = float(max(pt - int(ct), 0))
        else:
            x_val = float(pt)

        if ttft is not None and ttft > 0:
            ttft_pairs.append((x_val, ttft))
            if turn == 1:
                turn1_ttfts.append(ttft)
            elif turn is not None and turn >= 2:
                warm_ttfts.append(ttft)

    edges = [
        ('<4k', 0.0, 4096.0),
        ('4k-16k', 4096.0, 16384.0),
        ('16k-32k', 16384.0, 32768.0),
        ('32k-64k', 32768.0, 65536.0),
        ('>=64k', 65536.0, float('inf')),
    ]

    return {
        'has_cached_tokens': has_cached_tokens,
        'overall_cache_hit_pct': round(total_cached / total_prompt * 100.0, 1) if (has_cached_tokens and total_prompt > 0) else None,
        'warm_turns_cache_hit_pct': round(warm_cached / warm_prompt * 100.0, 1) if (has_cached_tokens and warm_prompt > 0) else None,
        'turn1_cold_ttft_p50_ms': _round_opt(_percentile(turn1_ttfts, 50), 1),
        'turn1_cold_ttft_p90_ms': _round_opt(_percentile(turn1_ttfts, 90), 1),
        'warm_turns_ttft_p50_ms': _round_opt(_percentile(warm_ttfts, 50), 1),
        'warm_turns_ttft_p90_ms': _round_opt(_percentile(warm_ttfts, 90), 1),
        'ttft_x_axis': 'uncached_prompt_tokens' if has_cached_tokens else 'prompt_tokens',
        'ttft_by_tokens': _bucket_stats(ttft_pairs, edges),
    }


def _analyze_decode_and_tpot(
    requests: Sequence[Dict[str, Any]],
    inflight: Sequence[Optional[int]],
) -> Dict[str, Any]:
    all_tpots: List[float] = []
    ctx_tpot_pairs: List[Tuple[float, float]] = []
    text_tpots: List[float] = []
    tool_tpots: List[float] = []
    text_ttfts: List[float] = []
    tool_ttfts: List[float] = []
    swallow_examples: List[Dict[str, Any]] = []

    has_tool_first = any(r.get('first_output_type') == 'tool_call' for r in requests)

    for idx, r in enumerate(requests):
        if not r.get('success'):
            continue
        tpot = _to_float(r.get('tpot_ms'))
        ttft = _to_float(r.get('ttft_ms'))
        med_itl = _to_float(r.get('median_itl_ms'))
        comp = int(r.get('completion_tokens') or 0)
        prompt = int(r.get('prompt_tokens') or 0)
        sse_chunks = r.get('sse_chunks')
        ctx_len = float(prompt + comp)

        if tpot is not None and tpot > 0:
            all_tpots.append(tpot)
            ctx_tpot_pairs.append((ctx_len, tpot))
            if has_tool_first:
                if r.get('first_output_type') == 'tool_call':
                    tool_tpots.append(tpot)
                else:
                    text_tpots.append(tpot)

            if (
                med_itl is not None
                and med_itl >= 1.6 * tpot
                and isinstance(sse_chunks, int)
                and comp >= 20
                and sse_chunks < 0.75 * comp
            ):
                swallow_examples.append(
                    {
                        'row_id': r.get('row_id'),
                        'index': r.get('index'),
                        'trace_id': r.get('trace_id'),
                        'turn_index': r.get('turn_index'),
                        'tpot_ms': round(tpot, 2),
                        'median_itl_ms': round(med_itl, 2),
                        'itl_to_tpot_ratio': round(med_itl / tpot, 2),
                        'completion_tokens': comp,
                        'sse_chunks': sse_chunks,
                        'in_flight_at_start': inflight[idx] if idx < len(inflight) else None,
                    }
                )

        if has_tool_first and ttft is not None and ttft > 0:
            if r.get('first_output_type') == 'tool_call':
                tool_ttfts.append(ttft)
            else:
                text_ttfts.append(ttft)

    slope_per_tok, corr_r = _ols_slope_and_r([x for x, _ in ctx_tpot_pairs], [y for _, y in ctx_tpot_pairs])
    slope_per_10k = round(slope_per_tok * 10000.0, 2) if slope_per_tok is not None else None

    ctx_edges = [
        ('<8k', 0.0, 8192.0),
        ('8k-16k', 8192.0, 16384.0),
        ('16k-32k', 16384.0, 32768.0),
        ('32k-64k', 32768.0, 65536.0),
        ('>=64k', 65536.0, float('inf')),
    ]

    by_first_output: Optional[Dict[str, Any]] = None
    if has_tool_first:
        by_first_output = {
            'text_or_reasoning_first': {
                'count': len(text_tpots),
                'tpot_p50_ms': _round_opt(_percentile(text_tpots, 50), 2),
                'tpot_p90_ms': _round_opt(_percentile(text_tpots, 90), 2),
                'ttft_p50_ms': _round_opt(_percentile(text_ttfts, 50), 1),
            },
            'tool_call_first': {
                'count': len(tool_tpots),
                'tpot_p50_ms': _round_opt(_percentile(tool_tpots, 50), 2),
                'tpot_p90_ms': _round_opt(_percentile(tool_tpots, 90), 2),
                'ttft_p50_ms': _round_opt(_percentile(tool_ttfts, 50), 1),
            },
        }

    return {
        'count': len(all_tpots),
        'p50_ms': _round_opt(_percentile(all_tpots, 50), 2),
        'p90_ms': _round_opt(_percentile(all_tpots, 90), 2),
        'mean_ms': _round_opt((sum(all_tpots) / len(all_tpots)) if all_tpots else None, 2),
        'slope_ms_per_10k_tokens': slope_per_10k,
        'context_correlation_r': _round_opt(corr_r, 3),
        'by_context_length': _bucket_stats(ctx_tpot_pairs, ctx_edges),
        'by_first_output_type': by_first_output,
        'special_token_swallow_count': len(swallow_examples),
        'special_token_swallow_examples': swallow_examples[:5],
    }


def _build_trace_score_lookup(inline_data: Optional[Dict[str, Any]]) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float], Dict[str, float]]:
    """Return ``(sem_exact, sem_fallback, raw_exact, raw_fallback)`` in percent (0..100)."""
    sem_e: Dict[str, List[float]] = {}
    sem_f: Dict[str, List[float]] = {}
    raw_e: Dict[str, List[float]] = {}
    raw_f: Dict[str, List[float]] = {}
    for turn in (inline_data or {}).get('per_turn') or []:
        if not isinstance(turn, dict):
            continue
        conv = str(turn.get('conversation_id') or '')
        rep = turn.get('repeat')
        key = trace_identity_key(conv, rep if isinstance(rep, int) else None)
        sem = _to_float(turn.get('semantic_score'))
        raw = _to_float(turn.get('score'))
        if sem is not None:
            sem_e.setdefault(key, []).append(sem * 100.0)
            sem_f.setdefault(conv, []).append(sem * 100.0)
        if raw is not None:
            raw_e.setdefault(key, []).append(raw * 100.0)
            raw_f.setdefault(conv, []).append(raw * 100.0)

    def _avg(m: Dict[str, List[float]]) -> Dict[str, float]:
        return {k: round(sum(v) / len(v), 2) for k, v in m.items() if v}

    return _avg(sem_e), _avg(sem_f), _avg(raw_e), _avg(raw_f)


def _analyze_inline_accuracy(
    inline_data: Dict[str, Any],
    max_output_tokens: Optional[int],
    top_k: int,
) -> Dict[str, Any]:
    raw_score = _to_float(inline_data.get('score'))
    sem_score = _to_float(inline_data.get('semantic_score'))
    tc_valid = _to_float(inline_data.get('tool_call_validity_rate'))
    osl = inline_data.get('osl') or {}
    turns_info = inline_data.get('turns') or {}
    per_turn = [t for t in (inline_data.get('per_turn') or []) if isinstance(t, dict)]

    near_max_count = 0
    if max_output_tokens and max_output_tokens > 0:
        threshold = max_output_tokens * 0.98
        for t in per_turn:
            comp = _to_float(t.get('completion_tokens'))
            if comp is not None and comp >= threshold:
                near_max_count += 1

    # Rank lowest-scoring turns (primary = semantic_score if available, else score)
    indexed_turns: List[Tuple[float, int, Dict[str, Any]]] = []
    for idx, t in enumerate(per_turn):
        primary = _to_float(t.get('semantic_score'))
        if primary is None:
            primary = _to_float(t.get('score'))
        if primary is None:
            continue
        indexed_turns.append((primary, idx, t))
    indexed_turns.sort(key=lambda item: (item[0], item[1]))

    lowest_turns: List[Dict[str, Any]] = []
    for _, idx, t in indexed_turns[:top_k]:
        sem_v = _to_float(t.get('semantic_score'))
        raw_v = _to_float(t.get('score'))
        lowest_turns.append(
            {
                'index': idx,
                'conversation_id': t.get('conversation_id'),
                'repeat': t.get('repeat'),
                'turn': t.get('turn'),
                'domain': t.get('domain'),
                'semantic_score_pct': round(sem_v * 100.0, 1) if sem_v is not None else None,
                'raw_iou_pct': round(raw_v * 100.0, 1) if raw_v is not None else None,
                'tool_call_valid': t.get('tool_call_valid'),
                'missing': bool(t.get('missing', False)),
                'completion_tokens': t.get('completion_tokens'),
                'expected_completion_tokens': t.get('expected_completion_tokens'),
                'gt_semantic_actions': t.get('gt_semantic_actions'),
                'model_semantic_actions': t.get('model_semantic_actions'),
                'gt_targets': t.get('gt_targets'),
                'model_targets': t.get('model_targets'),
            }
        )

    domains_summary: Dict[str, Dict[str, Any]] = {}
    for domain_name, d_info in (inline_data.get('domains') or {}).items():
        if not isinstance(d_info, dict):
            continue
        d_raw = _to_float(d_info.get('score'))
        d_sem = _to_float(d_info.get('semantic_score'))
        domains_summary[domain_name] = {
            'turns': d_info.get('turns') or d_info.get('scored'),
            'semantic_score_pct': round(d_sem * 100.0, 2) if d_sem is not None else None,
            'raw_iou_pct': round(d_raw * 100.0, 2) if d_raw is not None else None,
        }

    sem_pct = round(sem_score * 100.0, 2) if sem_score is not None else None
    raw_pct = round(raw_score * 100.0, 2) if raw_score is not None else None
    return {
        'semantic_score_pct': sem_pct,
        'raw_iou_pct': raw_pct,
        'semantic_minus_iou_pp': round(sem_pct - raw_pct, 2) if (sem_pct is not None and raw_pct is not None) else None,
        'tool_call_validity_pct': round(tc_valid * 100.0, 1) if tc_valid is not None else None,
        'turns': {
            'scored': turns_info.get('scored', len(per_turn)),
            'observed': turns_info.get('observed'),
            'missing': turns_info.get('missing', 0),
            'excluded': len(inline_data.get('excluded_turns') or []),
        },
        'domains': domains_summary,
        'osl': {
            'mean_completion_tokens': _round_opt(_to_float(osl.get('mean_completion_tokens')), 1),
            'mean_expected_completion_tokens': _round_opt(_to_float(osl.get('mean_expected_completion_tokens')), 1),
            'token_length_ratio': _round_opt(_to_float(osl.get('token_length_ratio')), 2),
            'char_length_ratio': _round_opt(_to_float(osl.get('char_length_ratio')), 2),
            'near_max_output_tokens_count': near_max_count,
            'max_output_tokens': max_output_tokens,
        },
        'lowest_score_turns': lowest_turns,
    }


def _extract_key_percentiles(run_obj: Any) -> List[Dict[str, Any]]:
    wanted = {'50%', '90%', '95%', '99%'}
    rows: List[Dict[str, Any]] = []
    pct_obj = getattr(run_obj, 'percentiles', None)
    if pct_obj is None:
        return rows
    for row in getattr(pct_obj, 'rows', []) or []:
        label = str(getattr(row, 'percentile', '') or '')
        if label not in wanted:
            continue
        rows.append(
            {
                'percentile': label,
                'latency_s': _round_opt(_to_float(getattr(row, 'latency', None)), 3),
                'ttft_ms': _round_opt(_to_float(getattr(row, 'ttft', None)), 1),
                'tpot_ms': _round_opt(_to_float(getattr(row, 'tpot', None)), 2),
                'itl_ms': _round_opt(_to_float(getattr(row, 'itl', None)), 2),
                'input_tokens': _round_opt(_to_float(getattr(row, 'input_tokens', None)), 0),
                'output_tokens': _round_opt(_to_float(getattr(row, 'output_tokens', None)), 0),
            }
        )
    return rows


def _extract_outliers(
    requests: Sequence[Dict[str, Any]],
    inflight: Sequence[Optional[int]],
    top_k: int,
) -> Dict[str, List[Dict[str, Any]]]:
    def _compact(idx: int, r: Dict[str, Any]) -> Dict[str, Any]:
        pt = int(r.get('prompt_tokens') or 0)
        ct = r.get('cached_tokens')
        hit = round(int(ct) / pt * 100.0, 1) if (ct is not None and pt > 0) else None
        return {
            'row_id': r.get('row_id'),
            'index': r.get('index'),
            'trace_id': r.get('trace_id'),
            'conversation_id': r.get('conversation_id'),
            'turn_index': r.get('turn_index'),
            'latency_s': _round_opt(_to_float(r.get('latency_s')), 3),
            'ttft_ms': _round_opt(_to_float(r.get('ttft_ms')), 1),
            'tpot_ms': _round_opt(_to_float(r.get('tpot_ms')), 2),
            'prompt_tokens': pt,
            'cached_tokens': ct,
            'cache_hit_pct': hit,
            'completion_tokens': int(r.get('completion_tokens') or 0),
            'first_output_type': r.get('first_output_type'),
            'in_flight_at_start': inflight[idx] if idx < len(inflight) else None,
        }

    ok_indexed = [(i, r) for i, r in enumerate(requests) if r.get('success')]
    failed_indexed = [(i, r) for i, r in enumerate(requests) if not r.get('success')]

    slowest = sorted(ok_indexed, key=lambda item: _to_float(item[1].get('latency_s')) or -1.0, reverse=True)[:top_k]
    highest_ttft = sorted(
        [(i, r) for i, r in ok_indexed if _to_float(r.get('ttft_ms')) is not None],
        key=lambda item: float(item[1]['ttft_ms']),
        reverse=True,
    )[:top_k]
    highest_tpot = sorted(
        [(i, r) for i, r in ok_indexed if (_to_float(r.get('tpot_ms')) or 0.0) > 0],
        key=lambda item: float(item[1]['tpot_ms']),
        reverse=True,
    )[:top_k]

    return {
        'slowest_requests': [_compact(i, r) for i, r in slowest],
        'highest_ttft': [_compact(i, r) for i, r in highest_ttft],
        'highest_tpot': [_compact(i, r) for i, r in highest_tpot],
        'failed_requests': [_compact(i, r) for i, r in failed_indexed[:top_k]],
    }


def _detect_run_findings(run_diag: Dict[str, Any], max_output_tokens: Optional[int]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    run_name = run_diag['dir_name']

    def _add(severity: str, category: str, message: str, evidence: Optional[Dict[str, Any]] = None) -> None:
        item: Dict[str, Any] = {'severity': severity, 'category': category, 'run': run_name, 'message': message}
        if evidence:
            item['evidence'] = evidence
        findings.append(item)

    failed = int(run_diag.get('failed_requests') or 0)
    total = int(run_diag.get('total_requests') or 0)
    if failed > 0:
        _add(
            'critical',
            'reliability',
            f'{failed}/{total} requests failed (success rate {run_diag.get("success_rate")}%). Inspect failed request row_ids.',
            {'failed_requests': failed, 'total_requests': total},
        )

    tier = run_diag.get('sample_tier')
    if tier == 'critical':
        _add(
            'warn',
            'sample_size',
            f'Small sample size ({total} requests < {CRITICAL_SAMPLE_THRESHOLD}): tail percentiles (P90/P95/P99) have low statistical confidence.',
            {'total_requests': total},
        )
    elif tier == 'warn':
        _add(
            'info',
            'sample_size',
            f'Moderate sample size ({total} requests < {WARN_SAMPLE_THRESHOLD}): interpret P95/P99 with caution.',
            {'total_requests': total},
        )

    # Thinking / max_output_tokens truncation check across all requests
    near_max_reqs = int(run_diag.get('near_max_output_tokens_requests') or 0)
    if max_output_tokens and near_max_reqs > 0:
        pct = round(near_max_reqs / max(total, 1) * 100.0, 1)
        _add(
            'warn' if pct >= 10.0 else 'info',
            'truncation',
            f'{near_max_reqs}/{total} requests ({pct}%) reached >=98% of max_output_tokens ({max_output_tokens}), indicating possible output/thinking truncation.',
            {'near_max_output_tokens_requests': near_max_reqs, 'max_output_tokens': max_output_tokens},
        )

    # Prefill & KV cache
    pc = run_diag.get('prefill_and_cache') or {}
    warm_hit = pc.get('warm_turns_cache_hit_pct')
    if warm_hit is not None and warm_hit < 70.0:
        _add(
            'warn',
            'prefill_cache',
            f'Warm-turn (Turn >= 2) KV cache hit rate is only {warm_hit}%, suggesting prefix-caching misses or KV eviction.',
            {'warm_turns_cache_hit_pct': warm_hit, 'overall_cache_hit_pct': pc.get('overall_cache_hit_pct')},
        )

    # Decode & TPOT
    dec = run_diag.get('decode_and_tpot') or {}
    slope = dec.get('slope_ms_per_10k_tokens')
    corr = dec.get('context_correlation_r')
    if slope is not None and corr is not None and dec.get('count', 0) >= 5 and slope >= 5.0 and corr >= 0.5:
        _add(
            'warn',
            'decode_tpot',
            f'TPOT scales noticeably with context length (+{slope} ms per 10k tokens, r={corr}).',
            {'slope_ms_per_10k_tokens': slope, 'r': corr},
        )

    swallow_cnt = int(dec.get('special_token_swallow_count') or 0)
    if swallow_cnt > 0:
        _add(
            'info',
            'decode_tpot',
            f'{swallow_cnt} request(s) show Median ITL >= 1.6x TPOT with sse_chunks << completion_tokens (likely special-token SSE filtering rather than GPU slowdown).',
            {'count': swallow_cnt},
        )

    by_first = dec.get('by_first_output_type')
    if by_first:
        txt = by_first.get('text_or_reasoning_first') or {}
        tool = by_first.get('tool_call_first') or {}
        t1, t2 = txt.get('tpot_p50_ms'), tool.get('tpot_p50_ms')
        if t1 and t2 and min(t1, t2) > 0 and abs(t2 - t1) / min(t1, t2) >= 0.25:
            _add(
                'info',
                'decode_tpot',
                f'TPOT diverges by first output type: Text/Reasoning first P50={t1} ms vs Tool-call first P50={t2} ms.',
                {'text_first_p50_ms': t1, 'tool_first_p50_ms': t2},
            )

    # Concurrency & timeline
    tl = run_diag.get('concurrency_and_timeline')
    if tl and (run_diag.get('parallel') or 1) > 1:
        drain_pct = tl.get('tail_drain_pct') or 0.0
        if drain_pct >= 25.0:
            _add(
                'warn',
                'concurrency',
                f'Tail drain accounts for {drain_pct}% ({tl.get("tail_drain_s")}s / {tl.get("wall_duration_s")}s) of wall time, reducing overall throughput vs steady state.',
                {'tail_drain_pct': drain_pct, 'avg_inflight': tl.get('avg_inflight'), 'target_parallel': tl.get('target_parallel')},
            )
        imb = tl.get('worker_imbalance_ratio')
        if imb is not None and imb >= 1.5:
            _add(
                'warn',
                'concurrency',
                f'Worker execution span imbalance is {imb}x across parallel workers; long traces dominate wall-clock time.',
                {'worker_imbalance_ratio': imb},
            )

    # Inline accuracy
    ia = run_diag.get('inline_accuracy')
    if ia:
        missing = int((ia.get('turns') or {}).get('missing') or 0)
        if missing > 0:
            _add('critical', 'accuracy', f'{missing} scorable turn(s) produced no assistant output (missing=true).', {'missing_turns': missing})
        tc_val = ia.get('tool_call_validity_pct')
        if tc_val is not None and tc_val < 95.0:
            _add('warn', 'accuracy', f'Tool-call syntactic validity is {tc_val}% (<95%). Inspect lowest-scoring turns.', {'tool_call_validity_pct': tc_val})
        diff_pp = ia.get('semantic_minus_iou_pp')
        if diff_pp is not None and diff_pp >= 15.0:
            _add(
                'info',
                'accuracy',
                f'Semantic Score ({ia.get("semantic_score_pct")}%) exceeds Raw IoU ({ia.get("raw_iou_pct")}%) by +{diff_pp} pp: model uses equivalent commands/workflows rather than exact reference shell executables.',
                {'semantic_score_pct': ia.get('semantic_score_pct'), 'raw_iou_pct': ia.get('raw_iou_pct')},
            )

    return findings


def diagnose_report(
    root: str,
    ref: str,
    *,
    run_name: Optional[str] = None,
    top_k: int = 5,
) -> Dict[str, Any]:
    """Build a structured, LLM-ready diagnostic summary for one perf report."""
    top_k = max(1, min(int(top_k), 25))
    resolved_root, rel_path = resolve_report_ref(root, ref)
    try:
        detail = perf_archive.build_run_detail(resolved_root, rel_path)
        run_items = perf_archive.list_run_items(resolved_root, rel_path)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    selected_items = select_run_item(run_items, run_name, require_single=False)
    run_dir = perf_archive.resolve_run_dir(resolved_root, rel_path)
    assert run_dir is not None
    loaded_runs = perf_archive._load_runs(run_dir, with_requests=False)
    loaded_by_dir = {r.dir_name: r for r in loaded_runs}

    # Build overview summary rows aligned with summary_columns
    summary_cols = detail.get('summary_columns') or []
    summary_rows_raw = detail.get('summary_rows') or []
    overview_rows: List[Dict[str, Any]] = []
    for idx, item in enumerate(run_items):
        row_vals = summary_rows_raw[idx]['values'] if idx < len(summary_rows_raw) else {}
        overview_rows.append(
            {
                'dir_name': item['dir_name'],
                'name': item['name'],
                'parallel': item['parallel'],
                'number': item['number'],
                'rate': item.get('rate'),
                'values': row_vals,
            }
        )

    config = detail.get('configuration') or {}
    max_output_tokens_val: Optional[int] = None
    if config.get('max_output_tokens') is not None:
        try:
            max_output_tokens_val = int(float(str(config['max_output_tokens'])))
        except ValueError:
            max_output_tokens_val = None

    is_input_only = bool(detail.get('is_embedding')) or (detail.get('api_type') in ('systemone', 'autotrust'))

    run_diagnostics: List[Dict[str, Any]] = []
    all_findings: List[Dict[str, Any]] = []

    for item in selected_items:
        dname = item['dir_name']
        idx = next((i for i, ri in enumerate(run_items) if ri['dir_name'] == dname), 0)
        summary_vals = summary_rows_raw[idx]['values'] if idx < len(summary_rows_raw) else {}

        req_metrics: Dict[str, Any] = {'requests': [], 'has_cached_tokens': False}
        if item.get('has_requests'):
            try:
                req_metrics = perf_archive.list_request_metrics(resolved_root, rel_path, dname)
            except PerfArchiveError:
                pass

        requests = req_metrics.get('requests') or []
        traces = req_metrics.get('traces') or []
        has_cached = bool(req_metrics.get('has_cached_tokens'))
        inflight = compute_inflight_at_start(requests)

        inline_data: Optional[Dict[str, Any]] = None
        if item.get('has_inline_accuracy'):
            try:
                inline_data = perf_archive.load_inline_accuracy(resolved_root, rel_path, dname)
            except PerfArchiveError:
                inline_data = None

        sem_e, sem_f, raw_e, raw_f = _build_trace_score_lookup(inline_data)
        id_map = build_trace_identity_map(traces)
        enriched_traces: List[Dict[str, Any]] = []
        for tr in traces:
            tid = str(tr.get('trace_id') or '')
            conv_id, rep = id_map.get(tid, (str(tr.get('conversation_id') or tid), 1))
            tkey = trace_identity_key(conv_id, rep)
            enriched = dict(tr)
            enriched['repeat'] = rep
            enriched['display_name'] = f'{conv_id} #{rep}' if rep > 1 else conv_id
            sem_v = sem_e.get(tkey, sem_f.get(conv_id))
            raw_v = raw_e.get(tkey, raw_f.get(conv_id))
            if sem_v is not None:
                enriched['semantic_score_pct'] = sem_v
            if raw_v is not None:
                enriched['raw_iou_pct'] = raw_v
            enriched_traces.append(enriched)

        slowest_traces = sorted(
            enriched_traces,
            key=lambda t: float(t.get('trace_latency_s') or 0.0),
            reverse=True,
        )[:top_k]

        near_max_reqs = 0
        if max_output_tokens_val and max_output_tokens_val > 0:
            thresh = max_output_tokens_val * 0.98
            near_max_reqs = sum(
                1 for r in requests if r.get('success') and int(r.get('completion_tokens') or 0) >= thresh
            )

        workload_rows = [
            {
                **w,
                'overall': _round_opt(_to_float(w.get('overall')), 2),
                'steady_state': _round_opt(_to_float(w.get('steady_state')), 2),
            }
            for w in (req_metrics.get('workload_throughput') or [])
            if isinstance(w, dict)
        ]
        run_diag: Dict[str, Any] = {
            'dir_name': dname,
            'name': item['name'],
            'parallel': item['parallel'],
            'number': item['number'],
            'rate': item.get('rate'),
            'total_requests': item['total_requests'],
            'succeed_requests': item['succeed_requests'],
            'failed_requests': max(0, int(item['total_requests']) - int(item['succeed_requests'])),
            'success_rate': item['success_rate'],
            'sample_tier': classify_sample_size(item['total_requests']),
            'near_max_output_tokens_requests': near_max_reqs,
            'summary': summary_vals,
            'percentiles': _extract_key_percentiles(loaded_by_dir.get(dname)),
            'workload_throughput': workload_rows,
            'prefill_and_cache': None if is_input_only else _analyze_prefill_and_cache(requests, has_cached),
            'decode_and_tpot': None if is_input_only else _analyze_decode_and_tpot(requests, inflight),
            'concurrency_and_timeline': _analyze_timeline_and_concurrency(
                requests, enriched_traces, item.get('parallel'), is_input_only
            ),
            'traces': {
                'total_traces': len(enriched_traces),
                'slowest_traces': slowest_traces,
            }
            if enriched_traces
            else None,
            'inline_accuracy': _analyze_inline_accuracy(inline_data, max_output_tokens_val, top_k) if inline_data else None,
            'outliers': _extract_outliers(requests, inflight, top_k) if requests else None,
        }
        run_findings = _detect_run_findings(run_diag, max_output_tokens_val)
        run_diag['findings'] = run_findings
        all_findings.extend(run_findings)
        run_diagnostics.append(run_diag)

    basic_info = detail.get('basic_info') or {}
    endpoint = basic_info.get('Endpoint') or basic_info.get('API Host')

    return {
        'report': {
            'root': resolved_root,
            'path': rel_path,
            'abs_path': run_dir,
            'model': detail.get('model'),
            'alias': detail.get('alias'),
            'description': detail.get('description'),
            'dataset': detail.get('dataset'),
            'dataset_path': config.get('dataset_path'),
            'api_type': detail.get('api_type'),
            'endpoint': endpoint,
            'created_at': format_timestamp(detail.get('generated_at')),
            'is_input_only': is_input_only,
            'num_runs': detail.get('num_runs'),
            'total_requests': detail.get('total_requests'),
            'configuration': config,
            'basic_info': basic_info,
        },
        'overview': {
            'columns': [
                {
                    'key': c['key'],
                    'label': c['label'],
                    'precision': (c.get('semantics') or {}).get('display_precision'),
                }
                for c in summary_cols
            ],
            'rows': overview_rows,
            'best_config': detail.get('best_config') or {},
            'recommendations': detail.get('recommendations') or [],
        },
        'findings': all_findings,
        'runs': run_diagnostics,
    }
