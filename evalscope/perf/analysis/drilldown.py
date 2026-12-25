"""On-demand drill-down tools for single traces, inline-accuracy turns, and requests."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from evalscope.service import perf_archive
from evalscope.service.perf_archive import PerfArchiveError

from .diagnostics import (
    PerfAnalysisError,
    _round_opt,
    _to_float,
    build_trace_identity_map,
    compute_inflight_at_start,
    resolve_report_ref,
    select_run_item,
    trace_identity_key,
)


def _truncate_text(value: Any, max_chars: int) -> Any:
    if max_chars <= 0 or not isinstance(value, str) or len(value) <= max_chars:
        return value
    omitted = len(value) - max_chars
    return f'{value[:max_chars]}\n... [truncated {omitted} chars; pass --full to view complete text]'


def _truncate_message(msg: Optional[Dict[str, Any]], max_chars: int) -> Optional[Dict[str, Any]]:
    if not isinstance(msg, dict) or max_chars <= 0:
        return msg
    out = dict(msg)
    for field in ('content', 'reasoning_content'):
        if field in out:
            out[field] = _truncate_text(out[field], max_chars)
    if isinstance(out.get('tool_calls'), list):
        truncated_tcs = []
        for tc in out['tool_calls']:
            if isinstance(tc, dict):
                tc_copy = dict(tc)
                if isinstance(tc_copy.get('function'), dict):
                    fn = dict(tc_copy['function'])
                    if 'arguments' in fn:
                        fn['arguments'] = _truncate_text(fn['arguments'], max_chars)
                    tc_copy['function'] = fn
                elif 'arguments' in tc_copy:
                    tc_copy['arguments'] = _truncate_text(tc_copy['arguments'], max_chars)
                truncated_tcs.append(tc_copy)
            else:
                truncated_tcs.append(tc)
        out['tool_calls'] = truncated_tcs
    return out


def inspect_trace(
    root: str,
    ref: str,
    trace_query: str,
    *,
    run_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect every turn of one trace (merging request timings and inline accuracy)."""
    resolved_root, rel_path = resolve_report_ref(root, ref)
    try:
        run_items = perf_archive.list_run_items(resolved_root, rel_path)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    run_item = select_run_item(run_items, run_name, require_single=True)[0]
    dname = run_item['dir_name']
    try:
        metrics = perf_archive.list_request_metrics(resolved_root, rel_path, dname)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    traces = metrics.get('traces') or []
    requests = metrics.get('requests') or []
    if not traces:
        raise PerfAnalysisError(f'Run "{dname}" has no trace metadata (single-turn or missing trace_id).')

    id_map = build_trace_identity_map(traces)
    q = trace_query.strip()

    # Match by #1-based index, exact trace_id, display_name ("conv #2"), conversation_id, or substring.
    selected: Optional[Dict[str, Any]] = None
    if q.startswith('#') and q[1:].isdigit():
        idx = int(q[1:]) - 1
        if 0 <= idx < len(traces):
            selected = traces[idx]
    if selected is None:
        for tr in traces:
            tid = str(tr.get('trace_id') or '')
            conv_id, rep = id_map.get(tid, (str(tr.get('conversation_id') or tid), 1))
            disp = f'{conv_id} #{rep}' if rep > 1 else conv_id
            if q in (tid, disp):
                selected = tr
                break
    if selected is None:
        conv_hits = [tr for tr in traces if str(tr.get('conversation_id') or '') == q]
        if len(conv_hits) == 1:
            selected = conv_hits[0]
        elif len(conv_hits) > 1:
            choices = ', '.join(
                f"{id_map[str(t['trace_id'])][0]} #{id_map[str(t['trace_id'])][1]} ({t['trace_id']})"
                for t in conv_hits[:6]
            )
            raise PerfAnalysisError(f'Multiple repeats match "{q}": {choices}')
    if selected is None:
        sub_hits = [
            tr
            for tr in traces
            if q.lower() in str(tr.get('trace_id') or '').lower()
            or q.lower() in str(tr.get('conversation_id') or '').lower()
        ]
        if len(sub_hits) == 1:
            selected = sub_hits[0]
        elif len(sub_hits) > 1:
            choices = ', '.join(str(t.get('conversation_id') or t.get('trace_id')) for t in sub_hits[:6])
            raise PerfAnalysisError(f'Ambiguous trace "{q}" matches: {choices}')

    if selected is None:
        available = ', '.join(str(t.get('conversation_id') or t.get('trace_id')) for t in traces[:8])
        raise PerfAnalysisError(f'Trace "{q}" not found in {dname}. Available: {available}')

    tid = str(selected['trace_id'])
    conv_id, rep = id_map.get(tid, (str(selected.get('conversation_id') or tid), 1))
    tkey = trace_identity_key(conv_id, rep)
    inflight = compute_inflight_at_start(requests)

    # Load inline accuracy turns if present
    inline_turns: List[Dict[str, Any]] = []
    if run_item.get('has_inline_accuracy'):
        try:
            ia = perf_archive.load_inline_accuracy(resolved_root, rel_path, dname)
            per_turn = ia.get('per_turn') or []
            exact = [
                (idx, t)
                for idx, t in enumerate(per_turn)
                if isinstance(t, dict) and trace_identity_key(str(t.get('conversation_id') or ''), t.get('repeat')) == tkey
            ]
            scoped = exact or [
                (idx, t) for idx, t in enumerate(per_turn) if isinstance(t, dict) and str(t.get('conversation_id') or '') == conv_id
            ]
            for idx, t in scoped:
                sem_v = _to_float(t.get('semantic_score'))
                raw_v = _to_float(t.get('score'))
                inline_turns.append(
                    {
                        'inline_index': idx,
                        'turn': t.get('turn'),
                        'dataset_turn': t.get('dataset_turn'),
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
        except PerfArchiveError:
            pass

    trace_requests: List[Dict[str, Any]] = []
    fallback_turn = 0
    for idx, r in enumerate(requests):
        if str(r.get('trace_id') or '') != tid:
            continue
        fallback_turn += 1
        pt = int(r.get('prompt_tokens') or 0)
        ct = r.get('cached_tokens')
        hit = round(int(ct) / pt * 100.0, 1) if (ct is not None and pt > 0) else None
        trace_requests.append(
            {
                'row_id': r.get('row_id'),
                'index': r.get('index'),
                'turn_index': r.get('turn_index') or fallback_turn,
                'start_offset_s': _round_opt(_to_float(r.get('start_offset_s')), 2),
                'latency_s': _round_opt(_to_float(r.get('latency_s')), 3),
                'ttft_ms': _round_opt(_to_float(r.get('ttft_ms')), 1),
                'tpot_ms': _round_opt(_to_float(r.get('tpot_ms')), 2),
                'median_itl_ms': _round_opt(_to_float(r.get('median_itl_ms')), 2),
                'prompt_tokens': pt,
                'cached_tokens': ct,
                'cache_hit_pct': hit,
                'completion_tokens': int(r.get('completion_tokens') or 0),
                'sse_chunks': r.get('sse_chunks'),
                'first_output_type': r.get('first_output_type'),
                'in_flight_at_start': inflight[idx] if idx < len(inflight) else None,
                'success': bool(r.get('success')),
            }
        )

    return {
        'report_alias': _resolve_report_alias(resolved_root, rel_path),
        'report_path': rel_path,
        'run': dname,
        'trace': {
            **selected,
            'conversation_id': conv_id,
            'repeat': rep,
            'display_name': f'{conv_id} #{rep}' if rep > 1 else conv_id,
        },
        'requests': trace_requests,
        'inline_accuracy_turns': inline_turns,
    }


def inspect_turn(
    root: str,
    ref: str,
    turn_index: int,
    *,
    run_name: Optional[str] = None,
    max_chars: int = 2000,
) -> Dict[str, Any]:
    """Inspect expected reference vs. actual model output for one inline-accuracy turn (0-based index)."""
    resolved_root, rel_path = resolve_report_ref(root, ref)
    try:
        run_items = perf_archive.list_run_items(resolved_root, rel_path)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    run_item = select_run_item(run_items, run_name, require_single=True)[0]
    dname = run_item['dir_name']
    try:
        ia = perf_archive.load_inline_accuracy(resolved_root, rel_path, dname)
        detail = perf_archive.load_inline_accuracy_turn(resolved_root, rel_path, dname, turn_index)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    per_turn = ia.get('per_turn') or []
    meta = per_turn[turn_index] if 0 <= turn_index < len(per_turn) and isinstance(per_turn[turn_index], dict) else {}
    sem_v = _to_float(meta.get('semantic_score'))
    raw_v = _to_float(meta.get('score'))

    return {
        'report_alias': _resolve_report_alias(resolved_root, rel_path),
        'report_path': rel_path,
        'run': dname,
        'index': turn_index,
        'conversation_id': detail.get('conversation_id'),
        'repeat': meta.get('repeat'),
        'turn': detail.get('turn'),
        'dataset_turn': detail.get('dataset_turn'),
        'domain': detail.get('domain'),
        'missing': bool(detail.get('missing', False)),
        'scoring': {
            'semantic_score_pct': round(sem_v * 100.0, 1) if sem_v is not None else None,
            'raw_iou_pct': round(raw_v * 100.0, 1) if raw_v is not None else None,
            'tool_call_valid': meta.get('tool_call_valid'),
            'completion_tokens': meta.get('completion_tokens'),
            'expected_completion_tokens': meta.get('expected_completion_tokens'),
            'gt_actions': meta.get('gt_actions'),
            'model_actions': meta.get('model_actions'),
            'gt_semantic_actions': meta.get('gt_semantic_actions'),
            'model_semantic_actions': meta.get('model_semantic_actions'),
            'gt_targets': meta.get('gt_targets'),
            'model_targets': meta.get('model_targets'),
            'gt_intents': meta.get('gt_intents'),
            'model_intent': meta.get('model_intent'),
        },
        'expected': _truncate_message(detail.get('expected'), max_chars),
        'model': _truncate_message(detail.get('model'), max_chars),
    }


def _extract_current_turn_io(conv: Dict[str, Any]) -> tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Extract only the current turn's input message(s) and model output message."""
    mode = conv.get('mode')
    if mode == 'agentic':
        prev_step = [m for m in (conv.get('previous_step') or []) if isinstance(m, dict)]
        last_asst = -1
        for i, m in enumerate(prev_step):
            if str(m.get('role') or '').lower() == 'assistant':
                last_asst = i
        turn_inputs = prev_step[last_asst + 1:] if last_asst >= 0 else prev_step
        model_out = conv.get('model_output')
        output_msg = model_out if isinstance(model_out, dict) else None
        return turn_inputs, output_msg

    msgs = [m for m in (conv.get('messages') or []) if isinstance(m, dict)]
    if not msgs:
        return [], None
    output_msg: Optional[Dict[str, Any]] = None
    if str(msgs[-1].get('role') or '').lower() == 'assistant':
        output_msg = msgs[-1]
        prefix = msgs[:-1]
    else:
        prefix = msgs
    last_asst = -1
    for i, m in enumerate(prefix):
        if str(m.get('role') or '').lower() == 'assistant':
            last_asst = i
    turn_inputs = prefix[last_asst + 1:] if last_asst >= 0 else prefix
    return turn_inputs, output_msg


def inspect_request(
    root: str,
    ref: str,
    row_id: int,
    *,
    run_name: Optional[str] = None,
    max_chars: int = 2000,
    repro_out: Optional[str] = None,
    repro_level: str = 'l0',
    show_content: bool = False,
) -> Dict[str, Any]:
    """Inspect timings and current-turn I/O of one request, optionally exporting L0/L1/L2 KV repro JSONL."""
    resolved_root, rel_path = resolve_report_ref(root, ref)
    try:
        run_items = perf_archive.list_run_items(resolved_root, rel_path)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    run_item = select_run_item(run_items, run_name, require_single=True)[0]
    dname = run_item['dir_name']

    try:
        metrics_bundle = perf_archive.list_request_metrics(resolved_root, rel_path, dname)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    requests = metrics_bundle.get('requests') or []
    inflight = compute_inflight_at_start(requests)
    req_entry: Optional[Dict[str, Any]] = None
    for idx, r in enumerate(requests):
        if r.get('row_id') == row_id:
            pt = int(r.get('prompt_tokens') or 0)
            ct = r.get('cached_tokens')
            req_entry = {
                **r,
                'latency_s': _round_opt(_to_float(r.get('latency_s')), 3),
                'ttft_ms': _round_opt(_to_float(r.get('ttft_ms')), 1),
                'tpot_ms': _round_opt(_to_float(r.get('tpot_ms')), 2),
                'avg_itl_ms': _round_opt(_to_float(r.get('avg_itl_ms')), 2),
                'median_itl_ms': _round_opt(_to_float(r.get('median_itl_ms')), 2),
                'uncached_tokens': max(0, pt - int(ct)) if ct is not None else None,
                'cache_hit_pct': round(int(ct) / pt * 100.0, 1) if (ct is not None and pt > 0) else None,
                'in_flight_at_start': inflight[idx] if idx < len(inflight) else None,
            }
            break

    try:
        conv = perf_archive.query_request_conversation(resolved_root, rel_path, dname, row_id)
    except PerfArchiveError as exc:
        raise PerfAnalysisError(exc.message) from exc

    turn_inputs, output_msg = _extract_current_turn_io(conv)
    if show_content:
        trunc_inputs = [_truncate_message(m, max_chars) for m in turn_inputs]
        trunc_output = _truncate_message(output_msg, max_chars) if output_msg is not None else None
        trunc_messages = [m for m in trunc_inputs if m is not None] + ([trunc_output] if trunc_output is not None else [])
    else:
        trunc_inputs = []
        trunc_output = None
        trunc_messages = []

    repro_info: Optional[Dict[str, Any]] = None
    if repro_out:
        try:
            repro = perf_archive.query_request_repro(resolved_root, rel_path, dname, row_id, level=repro_level)
        except PerfArchiveError as exc:
            raise PerfAnalysisError(exc.message) from exc
        out_abs = os.path.abspath(repro_out)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        with open(out_abs, 'w', encoding='utf-8') as f:
            f.write(repro['jsonl'])
            if not repro['jsonl'].endswith('\n'):
                f.write('\n')
        repro_info = {
            'output_path': out_abs,
            'level': repro.get('level', repro_level),
            'mode': repro.get('mode'),
            'line_count': repro.get('line_count'),
            'warmup_count': repro.get('warmup_count'),
            'has_warmup': bool(repro.get('has_warmup')),
            'warmup_message_count': repro.get('warmup_message_count'),
            'target_message_count': repro.get('target_message_count'),
            'bytes': len(repro['jsonl'].encode('utf-8')),
        }

    conv_payload: Dict[str, Any] = {
        'mode': conv.get('mode'),
        'index': conv.get('index'),
        'total_messages': conv.get('total_messages'),
        'truncated': conv.get('truncated'),
        'request_body_summary': _summarize_request_body(conv.get('request_body')),
    }
    if show_content:
        conv_payload.update(
            {
                'input_messages': trunc_inputs,
                'output_message': trunc_output,
                'messages': trunc_messages,
                'prompt': _truncate_text(conv.get('prompt'), max_chars),
                'reply': _truncate_text(conv.get('reply'), max_chars),
            }
        )

    return {
        'report_alias': _resolve_report_alias(resolved_root, rel_path),
        'report_path': rel_path,
        'run': dname,
        'row_id': row_id,
        'show_content': bool(show_content),
        'metrics': req_entry,
        'conversation': conv_payload,
        'repro': repro_info,
    }


def _resolve_report_alias(root: str, rel_path: str) -> Optional[str]:
    try:
        detail = perf_archive.build_run_detail(root, rel_path)
        alias = detail.get('alias') if isinstance(detail, dict) else None
        if isinstance(alias, str) and alias.strip():
            return alias.strip()
    except Exception:
        pass
    return None


def _summarize_request_body(body: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(body, dict):
        return None
    summary: Dict[str, Any] = {}
    for k in ('model', 'max_tokens', 'max_output_tokens', 'max_completion_tokens', 'temperature', 'top_p', 'stream', 'ignore_eos'):
        if k in body:
            summary[k] = body[k]
    if isinstance(body.get('messages'), list):
        summary['message_count'] = len(body['messages'])
    if isinstance(body.get('tools'), list):
        summary['tool_count'] = len(body['tools'])
    return summary


def export_repro(
    root: str,
    ref: str,
    row_id: int,
    output_path: str,
    *,
    run_name: Optional[str] = None,
    level: str = 'l0',
) -> Dict[str, Any]:
    """Convenience wrapper that exports an L0/L1/L2 KV-cache reproduction JSONL for *row_id*."""
    res = inspect_request(root, ref, row_id, run_name=run_name, max_chars=200, repro_out=output_path, repro_level=level)
    assert res['repro'] is not None
    return res['repro']
