"""Historical perf-run archive: discovery, view-models, request paging.

This module holds all the non-HTTP logic behind the ``/api/v1/perf/*`` archive
endpoints so the Flask blueprint stays thin (route parsing + JSON/error
translation only). Functions raise :class:`PerfArchiveError` with an HTTP status
so the blueprint can map failures to responses uniformly.

Loading is metadata-only by default (summary + percentiles); per-request DB rows
are read lazily and page-by-page (see :func:`query_request_page`) so list/detail
endpoints never pull entire historical request tables into memory.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import statistics
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from evalscope.perf.utils.perf_constants import Metrics
from evalscope.perf.utils.report.summary import (
    build_basic_info,
    build_best_config,
    build_recommendations,
    build_run_config,
    build_summary_table,
    is_embedding,
)
from evalscope.utils.logger import get_logger
from evalscope.utils.uri_utils import sanitize_endpoint

from .utils import recorded_start_time

logger = get_logger()

# Recognized perf run-directory markers (mirror perf_data.py).
_PARALLEL_RE = re.compile(r'^parallel_(\d+)_number_(\d+)$')
_RATE_RE = re.compile(r'^rate_(-?[\d.]+)_number_(\d+)$')
# Bound recursive scan depth so large output trees stay cheap to walk.
MAX_SCAN_DEPTH = 3


class PerfArchiveError(Exception):
    """Domain error carrying an HTTP status for the blueprint to translate."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


# ------------------------------------------------------------------
# Discovery / path resolution
# ------------------------------------------------------------------


def is_run_dir(entry_path: str) -> bool:
    """Return True when *entry_path* is a perf-run directory.

    A perf-run directory either contains ``perf_report.html`` directly or has at
    least one ``parallel_*_number_*`` / ``rate_*_number_*`` sub-directory that
    holds a ``benchmark_summary.json`` file.
    """
    if os.path.isfile(os.path.join(entry_path, 'perf_report.html')):
        return True
    try:
        for child in os.listdir(entry_path):
            if not (_PARALLEL_RE.match(child) or _RATE_RE.match(child)):
                continue
            if os.path.isfile(os.path.join(entry_path, child, 'benchmark_summary.json')):
                return True
    except OSError:
        return False
    return False


def scan_perf_runs(root: str) -> List[str]:
    """Recursively discover perf-run directories under *root* (bounded depth).

    Returns a sorted (desc) list of paths relative to *root*. Covers both the
    CLI layout (``<ts>/<model>/``) and the service layout (``<task_id>/perf/``)
    because both share the same marker files.
    """
    if not root or not os.path.isdir(root):
        return []

    root = os.path.abspath(root)
    root_real = os.path.realpath(root)
    found: List[str] = []

    def _walk(current: str, depth: int) -> None:
        if depth > MAX_SCAN_DEPTH:
            return
        try:
            entries = sorted(os.listdir(current))
        except OSError:
            return
        for name in entries:
            if name == '_repro':
                continue
            entry_path = os.path.join(current, name)
            if not os.path.isdir(entry_path):
                continue
            # Reject entries whose realpath escapes the outputs root (e.g. via a
            # symlink pointing outside the tree) to avoid reading foreign files.
            if not os.path.realpath(entry_path).startswith(root_real + os.sep):
                continue
            if is_run_dir(entry_path):
                found.append(os.path.relpath(entry_path, root))
                # Do not descend further: its children are individual runs.
                continue
            _walk(entry_path, depth + 1)

    _walk(root, 0)
    return sorted(found, reverse=True)


def extract_timestamp(rel_path: str, abs_path: str) -> str:
    """Return when a perf run started: its task manifest, its id, a dated path segment, or finally its mtime.

    Service-launched runs live in ``<task_id>/perf``: the task manifest and the ``perf_<epoch ms>`` id are one
    level above the run directory. The directory mtime changes when outputs are copied or restored, so it is
    only a last resort.
    """
    segments = rel_path.replace('\\', '/').split('/')
    task_dir = os.path.normpath(abs_path)
    for _ in segments[1:]:
        task_dir = os.path.dirname(task_dir)
    recorded = recorded_start_time(segments[0], task_dir if os.path.basename(task_dir) == segments[0] else None)
    if recorded:
        return recorded
    for seg in segments:
        base_seg = re.sub(r'_(?:eval|perf)$', '', seg)
        for fmt in ('%Y%m%d_%H%M%S', '%Y%m%d'):
            try:
                return datetime.strptime(base_seg, fmt).isoformat()
            except ValueError:
                continue
    try:
        return datetime.fromtimestamp(os.path.getmtime(abs_path)).isoformat()
    except OSError:
        return ''


def resolve_run_dir(root: str, rel_path: str) -> Optional[str]:
    """Resolve *rel_path* against *root*, rejecting path traversal.

    Returns the absolute directory path, or ``None`` when the resolved path
    escapes *root* or is not a directory.
    """
    root_real = os.path.realpath(root)
    target = os.path.realpath(os.path.join(root_real, rel_path))
    if target != root_real and not target.startswith(root_real + os.sep):
        return None
    if not os.path.isdir(target):
        return None
    return target


def _load_runs(run_dir: str, *, with_requests: bool = False):
    """Load runs from *run_dir* via RunLoader (lazy import to avoid cycles).

    Defaults to metadata-only loading; per-request DB rows are skipped unless
    *with_requests* is set.
    """
    from evalscope.perf.utils.report.perf_data import RunLoader

    return RunLoader.load_all(run_dir, with_requests=with_requests)


def _find_run(runs, run_name: str):
    """Return the RunData whose dir_name matches *run_name* (regex-validated), or None."""
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        return None
    for r in runs:
        if r.dir_name == run_name:
            return r
    return None


# ------------------------------------------------------------------
# View-models
# ------------------------------------------------------------------


def _build_identity_metadata(args_dict: dict) -> dict:
    """Return explicit identity plus a sanitized endpoint host for web views."""
    metadata = {}

    provider = args_dict.get('provider')
    if isinstance(provider, str) and provider.strip():
        metadata['provider'] = provider.strip()

    protocol = args_dict.get('protocol')
    if isinstance(protocol, str) and protocol.strip():
        metadata['protocol'] = protocol.strip()

    alias = args_dict.get('alias')
    if isinstance(alias, str) and alias.strip():
        metadata['alias'] = alias.strip()

    description = args_dict.get('description')
    if isinstance(description, str) and description.strip():
        metadata['description'] = description.strip()

    endpoint = sanitize_endpoint(args_dict.get('url'))
    if endpoint:
        metadata['api_host'] = endpoint

    return metadata


def _weighted_avg_tokens(run_dir: str, runs) -> tuple[Optional[float], Optional[float]]:
    """Average input/output tokens per request across runs, weighted by successes.

    Falls back to a simple mean when no run has succeeded requests. Returns
    ``(None, None)`` when historical summaries do not contain token fields, so
    callers can distinguish missing data from a legitimate zero-token value.
    """
    token_runs = []
    for run in runs:
        try:
            with open(os.path.join(run_dir, run.dir_name, 'benchmark_summary.json'), 'r', encoding='utf-8') as f:
                raw = json.load(f)
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue
        if Metrics.AVERAGE_INPUT_TOKENS_PER_REQUEST not in raw or Metrics.AVERAGE_OUTPUT_TOKENS_PER_REQUEST not in raw:
            continue
        token_runs.append(run)

    if not token_runs:
        return None, None

    total_weight = sum(r.summary.succeed_requests for r in token_runs)
    if total_weight > 0:
        avg_in = sum(r.summary.avg_input_tokens * r.summary.succeed_requests for r in token_runs) / total_weight
        avg_out = sum(r.summary.avg_output_tokens * r.summary.succeed_requests for r in token_runs) / total_weight
    else:
        avg_in = sum(r.summary.avg_input_tokens for r in token_runs) / len(token_runs)
        avg_out = sum(r.summary.avg_output_tokens for r in token_runs) / len(token_runs)
    return round(avg_in, 1), round(avg_out, 1)


def build_run_summary(rel_path: str, abs_path: str) -> Optional[dict]:
    """Build lightweight list-item metadata for one perf-run directory."""
    runs = _load_runs(abs_path, with_requests=False)
    has_html = os.path.isfile(os.path.join(abs_path, 'perf_report.html'))
    if not runs:
        if not has_html:
            return None
        return {
            'path': rel_path,
            'model': os.path.basename(rel_path.rstrip('/')),
            'api_type': '',
            'dataset': '',
            'num_runs': 0,
            'total_requests': 0,
            'success_rate': 0.0,
            'best_rps': 0.0,
            'best_latency': 0.0,
            'is_embedding': False,
            'has_html': has_html,
            'timestamp': extract_timestamp(rel_path, abs_path),
        }

    first_args = runs[0].args or {}
    identity = _build_identity_metadata(first_args)
    api_type = first_args.get('api', '')
    total_requests = sum(r.summary.total_requests for r in runs)
    total_succeed = sum(r.summary.succeed_requests for r in runs)
    success_rate = round(total_succeed / total_requests * 100, 1) if total_requests else 0.0
    best_rps = max(r.summary.request_throughput for r in runs)
    valid_lat = [r.summary.avg_latency for r in runs if r.summary.avg_latency >= 0]
    best_latency = min(valid_lat) if valid_lat else 0.0
    avg_input_tokens, avg_output_tokens = _weighted_avg_tokens(abs_path, runs)

    summary = {
        'path': rel_path,
        'model': first_args.get('model', first_args.get('model_id', 'N/A')),
        'api_type': api_type,
        'dataset': first_args.get('dataset', ''),
        'num_runs': len(runs),
        'total_requests': total_requests,
        'success_rate': success_rate,
        'best_rps': round(best_rps, 4),
        'best_latency': round(best_latency, 4),
        'is_embedding': is_embedding(api_type),
        'has_html': has_html,
        'timestamp': extract_timestamp(rel_path, abs_path),
        'concurrency': sorted({r.parallel for r in runs if r.parallel > 0}),
        **identity,
    }
    if avg_input_tokens is not None and avg_output_tokens is not None:
        summary['avg_input_tokens'] = avg_input_tokens
        summary['avg_output_tokens'] = avg_output_tokens
    return summary


def list_run_summaries(root: str) -> List[dict]:
    """Scan *root* and return list-item metadata for every perf run (sorted desc)."""
    root_abs = os.path.abspath(root)
    runs: List[dict] = []
    for rel_path in scan_perf_runs(root_abs):
        try:
            meta = build_run_summary(rel_path, os.path.join(root_abs, rel_path))
        except Exception as e:
            logger.warning(f'Skipping unreadable perf run {rel_path}: {e}')
            continue
        if meta is not None:
            runs.append(meta)
    runs.sort(key=lambda x: x['timestamp'], reverse=True)
    return runs


def build_run_detail(root: str, rel_path: str) -> dict:
    """Build native-render metadata for a single perf-run directory."""
    from evalscope.perf.utils.report.perf_data import RunLoader

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)

    runs = _load_runs(run_dir, with_requests=False)
    if not runs:
        raise PerfArchiveError(f'No perf runs found under: {rel_path}', 404)

    first_args = runs[0].args or {}
    identity = _build_identity_metadata(first_args)
    api_type = first_args.get('api', '')
    is_emb = is_embedding(api_type)
    input_only = Metrics.is_input_only(api_type)
    request_counts = [RunLoader.count_request_samples(os.path.join(run_dir, run.dir_name)) for run in runs]
    summary_columns, summary_rows = build_summary_table(runs, input_only, request_counts)

    basic_info = dict(build_basic_info(first_args, runs, input_only))
    if identity.get('provider'):
        basic_info['Provider'] = identity['provider']
    if identity.get('protocol'):
        basic_info['Protocol'] = identity['protocol']
    if identity.get('api_host'):
        basic_info['API Host'] = identity['api_host']

    return {
        'path': rel_path,
        'model': first_args.get('model', first_args.get('model_id', 'N/A')),
        'api_type': api_type,
        'dataset': first_args.get('dataset', 'N/A'),
        'alias': identity.get('alias'),
        'description': identity.get('description'),
        'generated_at': extract_timestamp(rel_path, run_dir),
        'basic_info': basic_info,
        'configuration': build_run_config(first_args, runs),
        'summary_columns': summary_columns,
        'summary_rows': summary_rows,
        'total_requests': sum(run.summary.total_requests for run in runs),
        'best_config': dict(build_best_config(runs)),
        'recommendations': build_recommendations(runs),
        'num_runs': len(runs),
        'is_embedding': is_emb,
        'has_html': os.path.isfile(os.path.join(run_dir, 'perf_report.html')),
    }


def list_run_items(root: str, rel_path: str) -> List[dict]:
    """List individual runs (parallel_*/rate_*) within a perf-run directory.

    Request counts come from a cheap ``COUNT(*)`` per run rather than loading
    every request row.
    """
    from evalscope.perf.utils.report.perf_data import RunLoader

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)

    runs = _load_runs(run_dir, with_requests=False)
    items: List[dict] = []
    for r in runs:
        pct = r.percentiles.to_list()
        num_requests = RunLoader.count_requests(os.path.join(run_dir, r.dir_name))
        items.append(
            {
                'dir_name': r.dir_name,
                'name': r.name,
                'parallel': r.parallel,
                'number': r.number,
                'rate': r.rate,
                'total_requests': r.summary.total_requests,
                'succeed_requests': r.summary.succeed_requests,
                'success_rate': r.success_rate,
                'num_requests': num_requests,
                'has_requests': num_requests > 0,
                'has_inline_accuracy': os.path.isfile(os.path.join(run_dir, r.dir_name, 'inline_accuracy.json')),
                'percentile_columns': list(pct[0].keys()) if pct else [],
                'percentile_rows': [list(p.values()) for p in pct],
            }
        )
    return items


def _format_request_table(
    records: List,
    *,
    offset: int,
    show_cache: bool,
    show_trace_cols: bool,
    include_rowid: bool = True,
    include_error_col: bool = False,
) -> Tuple[List[str], List[dict]]:
    columns = ['#']
    if show_trace_cols:
        columns += ['Trace', 'Turn']
    columns += ['Latency(s)', 'TTFT(ms)', 'TPOT(ms)', 'Prompt']
    if show_cache:
        columns.append('Cache hit')
    columns += ['Completion', 'Success']
    if include_error_col:
        columns.append('Error')

    rows = []
    for i, r in enumerate(records):
        row: dict = {'#': offset + i + 1}
        if show_trace_cols:
            row['Trace'] = r.conversation_id or r.trace_id or '—'
            row['Turn'] = r.turn_index
        row.update(
            {
                'Latency(s)': round(r.latency, 3),
                'TTFT(ms)': round(r.first_chunk_latency, 1) if r.first_chunk_latency is not None else None,
                'TPOT(ms)': round(r.time_per_output_token, 1) if r.time_per_output_token is not None else None,
                'Prompt': r.prompt_tokens,
            }
        )
        if show_cache:
            # "cached (rate)". A server that reported nothing for this request
            # yields None rather than a misleading 0%.
            if r.cached_tokens is None or not r.prompt_tokens:
                row['Cache hit'] = None
            else:
                rate = r.cached_tokens / r.prompt_tokens * 100.0
                row['Cache hit'] = f'{r.cached_tokens} ({rate:.1f}%)'
        row['Completion'] = r.completion_tokens
        if r.success:
            warnings: List[str] = []
            if r.decode_errors > 0:
                warnings.append(f'UTF-8×{r.decode_errors}')
            if r.sse_parse_errors > 0:
                warnings.append(f'SSE×{r.sse_parse_errors}')
            row['Success'] = f'OK ({", ".join(warnings)})' if warnings else 'OK'
        else:
            row['Success'] = f'FAIL ({r.status_code})' if r.status_code else 'FAIL'
        if include_error_col:
            row['Error'] = r.error or ''
        # Identifies the request independently of the table's filter and page.
        if include_rowid and r.rowid is not None:
            row['_rowid'] = r.rowid
        rows.append(row)
    return columns, rows


def query_request_page(
    root: str,
    rel_path: str,
    run_name: str,
    status: Optional[str],
    page: int,
    page_size: int,
    trace_id: Optional[str] = None,
) -> dict:
    """Return a paginated page of per-request records for one run (DB-backed)."""
    from evalscope.perf.utils.report.perf_data import RunLoader

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)

    status = status if status in ('success', 'failed') else None
    trace_id = trace_id.strip() if isinstance(trace_id, str) and trace_id.strip() else None
    page = max(1, page)
    page_size = max(1, min(500, page_size))
    offset = (page - 1) * page_size

    records, total = RunLoader.query_requests(
        sub_dir, status=status, trace_id=trace_id, offset=offset, limit=page_size
    )
    # Unfiltered row count drives has_db; avoid an extra query when unfiltered.
    db_total = RunLoader.count_requests(sub_dir) if (status or trace_id) else total
    # The cache column is shown only when the run has cached-token data. Decided for
    # the whole run, not per page, so the table's columns stay stable while paging.
    show_cache = RunLoader.has_cached_tokens(sub_dir)
    # Show Trace/Turn columns when filtering a trace or when the page carries multiple traces.
    distinct_traces = {r.trace_id for r in records if r.trace_id}
    show_trace_cols = bool(trace_id) or len(distinct_traces) > 1

    columns, rows = _format_request_table(
        records, offset=offset, show_cache=show_cache, show_trace_cols=show_trace_cols
    )

    return {
        'columns': columns,
        'rows': rows,
        'total': total,
        'page': page,
        'page_size': page_size,
        'has_db': db_total > 0,
    }


def export_requests_csv(
    root: str,
    rel_path: str,
    run_name: str,
    status: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> Tuple[str, str]:
    """Export all matching per-request rows for one run as CSV in sent order."""
    from evalscope.perf.utils.report.perf_data import RunLoader

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)

    status = status if status in ('success', 'failed') else None
    trace_id = trace_id.strip() if isinstance(trace_id, str) and trace_id.strip() else None

    records, _ = RunLoader.query_requests(sub_dir, status=status, trace_id=trace_id, offset=0, limit=None)
    show_cache = RunLoader.has_cached_tokens(sub_dir)
    distinct_traces = {r.trace_id for r in records if r.trace_id}
    show_trace_cols = bool(trace_id) or len(distinct_traces) > 1
    has_errors = any(bool(r.error) for r in records)

    columns, rows = _format_request_table(
        records,
        offset=0,
        show_cache=show_cache,
        show_trace_cols=show_trace_cols,
        include_rowid=False,
        include_error_col=has_errors,
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    for row in rows:
        writer.writerow(['' if row.get(col) is None else row.get(col) for col in columns])

    safe_run = re.sub(r'[^A-Za-z0-9._-]+', '_', run_name)
    suffix = f'_{status}' if status else ''
    filename = f'requests_{safe_run}{suffix}.csv'
    return buf.getvalue(), filename


def query_request_conversation(root: str, rel_path: str, run_name: str, row_id: int) -> dict:
    """Return the conversation window for one request row.

    Standard chat requests return the last two user/assistant turns; agentic
    tool-calling requests return the previous step delta, structured model
    output, and context metadata.
    """
    from evalscope.perf.utils.report.perf_data import (
        RunLoader,
        agentic_previous_step,
        extract_tool_names,
        is_agentic_dialogue,
        last_two_turns,
        normalize_conversation_message,
    )

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)

    stored = RunLoader.load_request_dialogue(sub_dir, row_id)
    if stored is None:
        raise PerfArchiveError(f'The request has no stored conversation: {row_id}', 404)

    raw_messages = stored['messages']
    reply_message = stored.get('reply_message')
    request_body = stored.get('request_body')
    has_kv_repro = isinstance(request_body, dict) and isinstance(request_body.get('messages'), list)

    payload: dict = {
        'row_id': row_id,
        'index': stored['index'],
        'has_kv_repro': has_kv_repro,
    }
    for key in ('prompt_tokens', 'cached_tokens', 'completion_tokens', 'success', 'latency_s', 'error', 'status_code'):
        if stored.get(key) is not None:
            payload[key] = stored[key]
    for key in ('decode_errors', 'sse_parse_errors'):
        if stored.get(key):
            payload[key] = stored[key]

    if is_agentic_dialogue(raw_messages, reply_message, request_body):
        prev_step, step_index, omitted = agentic_previous_step(raw_messages)
        model_out = normalize_conversation_message(reply_message) if isinstance(reply_message, dict) else None
        payload['mode'] = 'agentic'
        payload['previous_step'] = prev_step
        if model_out is not None:
            payload['model_output'] = model_out
        payload['messages'] = prev_step + ([model_out] if model_out is not None else [])
        payload['total_messages'] = len(raw_messages)
        payload['omitted_messages'] = omitted
        payload['step_index'] = step_index
        tools = extract_tool_names(request_body)
        if tools:
            payload['tools'] = tools
        return payload

    messages = last_two_turns(raw_messages, stored['reply'])
    reasoning = reply_message.get('reasoning_content') if isinstance(reply_message, dict) else None
    if isinstance(reasoning, str) and reasoning:
        if messages and messages[-1].get('role') == 'assistant' and stored['reply']:
            messages[-1]['reasoning_content'] = reasoning
        elif not stored['reply']:
            messages.append({'role': 'assistant', 'content': '', 'reasoning_content': reasoning})
    payload['mode'] = 'chat'
    payload['messages'] = messages
    return payload


_REPRO_DIR_NAME = '_repro'
_MAX_UPLOAD_REPRO_BYTES = 50 * 1024 * 1024  # 50 MiB


def _safe_slug(raw: Optional[str], fallback: str, max_len: int = 48) -> str:
    text = re.sub(r'[^A-Za-z0-9._-]+', '_', (raw or '').strip()).strip('._-')
    return (text[:max_len] or fallback)


def _write_repro_file(root: str, filename: str, jsonl_text: str) -> str:
    """Atomically write *jsonl_text* under ``<root>/_repro/<filename>`` and return its absolute path."""
    root_abs = os.path.abspath(root or './outputs')
    repro_dir = os.path.join(root_abs, _REPRO_DIR_NAME)
    os.makedirs(repro_dir, exist_ok=True)
    safe_name = os.path.basename(filename)
    if not safe_name.endswith('.jsonl'):
        safe_name = f'{safe_name}.jsonl'
    dest_path = os.path.join(repro_dir, safe_name)
    # Reject any accidental traversal out of repro_dir.
    repro_real = os.path.realpath(repro_dir)
    dest_real = os.path.realpath(dest_path)
    if not dest_real.startswith(repro_real + os.sep):
        raise PerfArchiveError('Invalid repro file path', 400)
    tmp_path = f'{dest_path}.{os.getpid()}.tmp'
    content = jsonl_text if jsonl_text.endswith('\n') else f'{jsonl_text}\n'
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            f.write(content)
        os.replace(tmp_path, dest_path)
    except OSError as exc:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise PerfArchiveError(f'Failed to write repro JSONL: {exc}', 500) from exc
    return os.path.abspath(dest_path)


def _load_request_repro_bundle(
    root: str,
    rel_path: str,
    run_name: str,
    row_id: int,
    *,
    level: str = 'l0',
    strip_model: bool = False,
) -> Tuple[dict, dict]:
    from evalscope.perf.utils.report.perf_data import (
        RunLoader,
        build_kv_repro_l1_requests,
        build_kv_repro_l2_requests,
        build_kv_repro_requests,
    )

    norm_level = (level or 'l0').strip().lower()
    if norm_level not in ('l0', 'l1', 'l2'):
        raise PerfArchiveError("level must be 'l0', 'l1', or 'l2'", 400)

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)

    stored = RunLoader.load_trace_requests_up_to(sub_dir, row_id)
    if stored is None:
        raise PerfArchiveError(f'The request has no replayable request body: {row_id}', 404)

    if norm_level == 'l2':
        repro = build_kv_repro_l2_requests(
            stored['turn_bodies'],
            stored.get('turn_replies') or [],
            strip_model=strip_model,
        )
    elif norm_level == 'l1':
        repro = build_kv_repro_l1_requests(stored['turn_bodies'], strip_model=strip_model)
    else:
        repro = build_kv_repro_requests(stored.get('request_body'), strip_model=strip_model)
    if repro is None:
        raise PerfArchiveError(f'The request has no replayable request body: {row_id}', 404)
    return stored, repro


def query_request_repro(
    root: str,
    rel_path: str,
    run_name: str,
    row_id: int,
    *,
    level: str = 'l0',
) -> dict:
    """Return an on-demand L0 (2-step) or L1 (full trace turns 1..k) KV-cache reproduction payload."""
    from evalscope.perf.utils.report.perf_data import is_agentic_dialogue

    stored, repro = _load_request_repro_bundle(root, rel_path, run_name, row_id, level=level, strip_model=False)
    mode = (
        'agentic'
        if is_agentic_dialogue(stored['messages'], stored.get('reply_message'), stored.get('request_body'))
        else 'chat'
    )
    return {
        'row_id': row_id,
        'index': stored['index'],
        'mode': mode,
        'trace_id': stored.get('trace_id'),
        'conversation_id': stored.get('conversation_id'),
        'turn_index': stored.get('turn_index'),
        'has_trace_l1': bool(stored.get('has_trace_l1')),
        'has_trace_l2': bool(stored.get('has_trace_l2')),
        **repro,
    }


def materialize_request_repro(
    root: str,
    rel_path: str,
    run_name: str,
    row_id: int,
    *,
    level: str = 'l0',
    strip_model: bool = True,
) -> dict:
    """Materialize an L0 or L1 KV-cache repro JSONL to ``<root>/_repro/`` for Tasks execution."""
    stored, repro = _load_request_repro_bundle(root, rel_path, run_name, row_id, level=level, strip_model=strip_model)
    target_raw = stored.get('request_body') or {}
    source_model = target_raw.get('model') if isinstance(target_raw.get('model'), str) else None
    stream_val = target_raw.get('stream')
    stream = True if stream_val is None else bool(stream_val)

    conv_or_req = stored.get('conversation_id') or stored.get('trace_id') or f"req{stored['index'] or row_id}"
    turn_idx = stored.get('turn_index')
    turn_tag = f'T{turn_idx}' if turn_idx is not None else f"req{stored['index'] or row_id}"
    norm_level = repro['level']
    digest = hashlib.sha256(
        f'{rel_path}|{run_name}|{row_id}|{norm_level}|{int(strip_model)}'.encode('utf-8')
    ).hexdigest()[:8]
    safe_conv = _safe_slug(conv_or_req, 'trace', max_len=36)
    file_name = f'repro_{safe_conv}_{turn_tag}_{norm_level}_{digest}.jsonl'

    # Embed per-line repro execution metadata so line_by_line runs record the
    # repro run's own trace_id and 1-based JSONL turn_index in benchmark_data.db
    # (stripped by AioHttpClient.post before sending HTTP requests).
    repro_reqs = repro.get('requests') or []
    repro_trace_id = f'repro-{norm_level}-{digest}'
    if repro_reqs:
        mat_lines: List[str] = []
        for idx, req_obj in enumerate(repro_reqs):
            enriched = dict(req_obj)
            enriched['_evalperf_meta'] = {
                'trace_id': repro_trace_id,
                'turn_index': idx + 1,
            }
            mat_lines.append(json.dumps(enriched, ensure_ascii=False))
        mat_jsonl = '\n'.join(mat_lines)
    else:
        mat_jsonl = repro['jsonl']

    file_path = _write_repro_file(root, file_name, mat_jsonl)

    alias_target = _safe_slug(conv_or_req, 'req', max_len=28)
    suggested_alias = f'repro_{alias_target}_{turn_tag}_{norm_level.upper()}'
    return {
        'file_path': file_path,
        'file_name': file_name,
        'level': norm_level,
        'line_count': repro['line_count'],
        'warmup_count': repro['warmup_count'],
        'stream': stream,
        'suggested_alias': suggested_alias,
        'source_model': source_model,
        'trace_id': stored.get('trace_id'),
        'conversation_id': stored.get('conversation_id'),
        'turn_index': turn_idx,
        'model_stripped': bool(strip_model),
    }


def save_uploaded_repro_jsonl(
    root: str,
    filename: str,
    raw_text: str,
    *,
    strip_model: bool = True,
) -> dict:
    """Validate and persist an uploaded KV-cache repro JSONL under ``<root>/_repro/``."""
    raw_bytes = raw_text.encode('utf-8', errors='strict')
    if len(raw_bytes) > _MAX_UPLOAD_REPRO_BYTES:
        raise PerfArchiveError('Repro JSONL file exceeds the 50 MB limit.', 400)

    cleaned = raw_text.lstrip('\ufeff')
    normalized: List[dict] = []
    source_model: Optional[str] = None
    for line_no, raw_line in enumerate(cleaned.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise PerfArchiveError(f'Line {line_no}: invalid JSON ({exc.msg})', 400) from exc
        if not isinstance(obj, dict):
            raise PerfArchiveError(
                f'Line {line_no}: expected a JSON request object (e.g. {{"messages": [...]}}).',
                400,
            )
        has_messages = isinstance(obj.get('messages'), list) and len(obj['messages']) > 0
        has_prompt = (isinstance(obj.get('prompt'), str) and bool(obj['prompt'])) or (
            isinstance(obj.get('prompt'), list) and len(obj['prompt']) > 0
        )
        if not (has_messages or has_prompt):
            raise PerfArchiveError(
                f'Line {line_no}: request object must include a non-empty "messages" list or "prompt".',
                400,
            )
        req = dict(obj)
        req.pop('rid', None)
        if source_model is None and isinstance(req.get('model'), str) and req['model'].strip():
            source_model = req['model'].strip()
        if strip_model:
            req.pop('model', None)
        normalized.append(req)

    if not normalized:
        raise PerfArchiveError('The uploaded JSONL file contains no requests.', 400)

    warmup_count = 0
    for req in normalized[:-1]:
        if req.get('max_tokens') == 1 or req.get('max_completion_tokens') == 1:
            warmup_count += 1
        else:
            break

    last_stream = normalized[-1].get('stream')
    stream = True if last_stream is None else bool(last_stream)

    jsonl = '\n'.join(json.dumps(req, ensure_ascii=False) for req in normalized)
    digest = hashlib.sha256(jsonl.encode('utf-8')).hexdigest()[:8]
    stem = os.path.splitext(os.path.basename(filename or 'repro.jsonl'))[0]
    safe_stem = _safe_slug(stem, 'repro', max_len=40)
    file_name = f'upload_{safe_stem}_{digest}.jsonl'
    file_path = _write_repro_file(root, file_name, jsonl)

    suggested_alias = safe_stem if safe_stem.lower().startswith('repro_') else f'repro_{safe_stem}'
    return {
        'file_path': file_path,
        'file_name': file_name,
        'level': 'upload',
        'line_count': len(normalized),
        'warmup_count': warmup_count,
        'stream': stream,
        'suggested_alias': suggested_alias,
        'source_model': source_model,
        'trace_id': None,
        'conversation_id': None,
        'turn_index': None,
        'model_stripped': bool(strip_model),
    }


def _load_json_rows(sub_dir: str, filename: str) -> Optional[List[dict]]:
    path = os.path.join(sub_dir, filename)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return None
    rows = data.get('rows') if isinstance(data, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else None


def _build_trace_items(requests: List[dict]) -> List[dict]:
    """Aggregate per-trace summary rows from sent-ordered request metric dicts."""
    grouped: dict = {}
    for req in requests:
        tid = req.get('trace_id')
        if not tid:
            continue
        grouped.setdefault(tid, []).append(req)

    items: List[dict] = []
    for tid, group in grouped.items():
        starts = [r['start_offset_s'] for r in group if r.get('start_offset_s') is not None]
        ends = [r['completed_offset_s'] for r in group if r.get('completed_offset_s') is not None]
        start_s = min(starts) if starts else 0.0
        end_s = max(ends) if ends else start_s
        ttfts = [r['ttft_ms'] for r in group if r.get('ttft_ms') is not None]
        tpots = [r['tpot_ms'] for r in group if r.get('tpot_ms') is not None and r['tpot_ms'] > 0]
        total_prompt = sum(int(r.get('prompt_tokens') or 0) for r in group)
        total_completion = sum(int(r.get('completion_tokens') or 0) for r in group)
        succeeded = [r for r in group if r.get('success')]
        cov_base = succeeded if succeeded else group
        reported_cache = [r for r in group if r.get('cached_tokens') is not None]
        reported_prompt = sum(int(r.get('prompt_tokens') or 0) for r in reported_cache)
        total_cached = sum(int(r['cached_tokens']) for r in reported_cache) if reported_cache else None
        cache_hit_rate = (
            round(total_cached / reported_prompt * 100.0, 2)
            if (total_cached is not None and reported_prompt > 0)
            else (0.0 if total_cached is not None else None)
        )
        cache_req_cov = (
            round(min(100.0, len(reported_cache) / len(cov_base) * 100.0), 1)
            if (total_cached is not None and cov_base)
            else None
        )
        base_prompt = sum(int(r.get('prompt_tokens') or 0) for r in cov_base)
        cache_tok_cov = (
            round(min(100.0, reported_prompt / base_prompt * 100.0), 1)
            if (total_cached is not None and base_prompt > 0)
            else None
        )
        first_req = min(group, key=lambda r: (r.get('turn_index') or 0, r['index']))
        conv_id = next((r.get('conversation_id') for r in group if r.get('conversation_id')), None)
        worker_id = next((r.get('worker_id') for r in group if r.get('worker_id') is not None), None)
        success_count = len(succeeded)
        item: dict = {
            'trace_id': tid,
            'turn_count': len(group),
            'success_count': success_count,
            'failed_count': len(group) - success_count,
            'start_offset_s': round(start_s, 3),
            'completed_offset_s': round(end_s, 3),
            'trace_latency_s': round(max(0.0, end_s - start_s), 3),
            'total_prompt_tokens': total_prompt,
            'total_completion_tokens': total_completion,
            'first_request_index': group[0]['index'],
            'last_request_index': group[-1]['index'],
        }
        if conv_id is not None:
            item['conversation_id'] = conv_id
        if worker_id is not None:
            item['worker_id'] = worker_id
        if first_req.get('ttft_ms') is not None:
            item['first_turn_ttft_ms'] = round(first_req['ttft_ms'], 1)
        if ttfts:
            item['avg_ttft_ms'] = round(sum(ttfts) / len(ttfts), 1)
        if tpots:
            item['avg_tpot_ms'] = round(sum(tpots) / len(tpots), 1)
        if total_cached is not None:
            item['total_cached_tokens'] = total_cached
        if cache_hit_rate is not None:
            item['cache_hit_rate'] = cache_hit_rate
        if cache_req_cov is not None:
            item['cache_request_coverage_pct'] = cache_req_cov
        if cache_tok_cov is not None:
            item['cache_token_coverage_pct'] = cache_tok_cov
        items.append(item)
    return items


def list_request_metrics(root: str, rel_path: str, run_name: str) -> dict:
    """Return the timings and token counts of every request of one run, in sent order.

    The page draws its per-request charts from this; it carries numbers only, so
    how they are drawn stays with the page.
    """
    from evalscope.perf.utils.report.perf_data import RunLoader

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    m_parallel = _PARALLEL_RE.match(run_name)
    m_rate = _RATE_RE.match(run_name)
    if not (m_parallel or m_rate):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)

    raw_records = RunLoader.load_requests_in_sent_order(
        sub_dir, include_first_output_type=True, include_trace_metadata=True
    )
    positive_starts = [r.start_time for r in raw_records if r.start_time > 0]
    wall_start = min(positive_starts) if positive_starts else None

    requests = []
    for position, r in enumerate(raw_records):
        itl = r.inter_token_latencies
        sse_chunks = (len(itl) + 1) if itl else (1 if (r.is_stream and r.first_chunk_latency is not None) else None)
        entry: dict = {
            'index': position,
            'row_id': r.rowid,
            'latency_s': r.latency,
            'ttft_ms': r.first_chunk_latency,
            'tpot_ms': r.time_per_output_token,
            'avg_itl_ms': (sum(itl) / len(itl)) if itl else None,
            'median_itl_ms': statistics.median(itl) if itl else None,
            'sse_chunks': sse_chunks,
            'first_output_type': r.first_output_type,
            'prompt_tokens': r.prompt_tokens,
            'completion_tokens': r.completion_tokens,
            # None when the server did not report it; never defaulted to 0.
            'cached_tokens': r.cached_tokens,
            'success': r.success,
        }
        if wall_start is not None and r.start_time > 0:
            entry['start_offset_s'] = round(max(0.0, r.start_time - wall_start), 4)
            if r.completed_time > 0:
                entry['completed_offset_s'] = round(max(0.0, r.completed_time - wall_start), 4)
            elif r.latency > 0:
                entry['completed_offset_s'] = round(max(0.0, r.start_time - wall_start + r.latency), 4)
        if r.trace_id is not None:
            entry['trace_id'] = r.trace_id
        if r.conversation_id is not None:
            entry['conversation_id'] = r.conversation_id
        if r.turn_index is not None:
            entry['turn_index'] = r.turn_index
        if r.worker_id is not None:
            entry['worker_id'] = r.worker_id
        if r.status_code is not None:
            entry['status_code'] = r.status_code
        if r.decode_errors > 0:
            entry['decode_errors'] = r.decode_errors
        if r.sse_parse_errors > 0:
            entry['sse_parse_errors'] = r.sse_parse_errors
        requests.append(entry)

    result: dict = {
        'run': run_name,
        'requests': requests,
        'has_cached_tokens': any(r['cached_tokens'] is not None for r in requests),
    }
    if m_parallel:
        result['parallel'] = int(m_parallel.group(1))
    traces = _build_trace_items(requests)
    if traces:
        result['traces'] = traces
    trace_summary = _load_json_rows(sub_dir, 'trace_summary.json')
    if trace_summary:
        result['trace_summary'] = trace_summary
    return result


def load_trace_percentiles(root: str, rel_path: str, run_name: str, trace_id: str) -> dict:
    """Recompute exact percentile rows (including token-level ITL) for a single trace."""
    from evalscope.perf.utils.db_util import get_percentile_results
    from evalscope.perf.utils.report.perf_data import RunLoader

    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    trace_id = trace_id.strip() if isinstance(trace_id, str) else ''
    if not trace_id:
        raise PerfArchiveError('trace_id is required', 400)

    db_path = os.path.join(sub_dir, 'benchmark_data.db')
    if not os.path.isfile(db_path):
        return {
            'run': run_name,
            'trace_id': trace_id,
            'percentile_columns': [],
            'percentile_rows': [],
        }

    args_data = RunLoader._load_json(os.path.join(sub_dir, 'benchmark_args.json')) or {}
    api_type = args_data.get('api') if isinstance(args_data, dict) else None
    enable_pd_metrics = bool(args_data.get('enable_pd_metrics')) if isinstance(args_data, dict) else False
    pct = get_percentile_results(
        db_path,
        api_type=api_type,
        enable_pd_metrics=enable_pd_metrics,
        trace_id=trace_id,
    ).to_list()
    columns = list(pct[0].keys()) if pct else []
    rows = [[p.get(col) for col in columns] for p in pct]
    return {
        'run': run_name,
        'trace_id': trace_id,
        'percentile_columns': columns,
        'percentile_rows': rows,
    }


def load_inline_accuracy(root: str, rel_path: str, run_name: str) -> dict:
    """Load ``inline_accuracy.json`` for a single perf run sub-directory."""
    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    report_path = os.path.join(sub_dir, 'inline_accuracy.json')
    if not os.path.isfile(report_path):
        raise PerfArchiveError(f'Inline accuracy report not found for run: {run_name}', 404)
    try:
        with open(report_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as exc:
        raise PerfArchiveError(f'Failed to read inline_accuracy.json: {exc}', 500) from exc
    if not isinstance(data, dict):
        raise PerfArchiveError('Invalid inline_accuracy.json format', 500)
    per_turn = [
        {k: v for k, v in item.items() if k not in ('expected_message', 'model_message')}
        if isinstance(item, dict)
        else item
        for item in (data.get('per_turn') or [])
    ]
    return {
        'run': run_name,
        'score': data.get('score'),
        'semantic_score': data.get('semantic_score'),
        'tool_call_validity_rate': data.get('tool_call_validity_rate'),
        'osl': data.get('osl'),
        'turns': data.get('turns') or {},
        'domains': data.get('domains') or {},
        'per_turn': per_turn,
        'excluded_turns': data.get('excluded_turns') or [],
    }


def _fallback_expected_from_dataset(sub_dir: str, conversation_id: str, turn: int) -> Optional[dict]:
    """Read one reference assistant row from ``dataset_path`` for runs predating embedded snapshots."""
    from evalscope.perf.utils.agentic_inline_scorer import _compact_assistant_snapshot

    args_path = os.path.join(sub_dir, 'benchmark_args.json')
    if not os.path.isfile(args_path):
        return None
    try:
        with open(args_path, 'r', encoding='utf-8') as f:
            args = json.load(f)
    except Exception:
        return None
    dataset_path = args.get('dataset_path') if isinstance(args, dict) else None
    if not isinstance(dataset_path, str) or not os.path.isfile(dataset_path):
        return None
    try:
        with open(dataset_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if (
                    str(row.get('conversation_id')) == conversation_id
                    and row.get('role') == 'assistant'
                    and int(row.get('turn', -1)) == turn
                ):
                    return _compact_assistant_snapshot(row)
    except Exception as exc:
        logger.warning(f'Failed to read reference turn from {dataset_path}: {exc}')
    return None


def _fallback_model_from_db(sub_dir: str, turn_index: int) -> Optional[dict]:
    """Reconstruct one model assistant message from ``benchmark_data.db`` for older runs."""
    import base64
    import io
    import sqlite3

    from evalscope.perf.utils.agentic_inline_scorer import (
        _compact_assistant_snapshot,
        reconstruct_assistant_message,
    )
    from evalscope.perf.utils.report.perf_data import _PlainDataUnpickler

    db_path = os.path.join(sub_dir, 'benchmark_data.db')
    if not os.path.isfile(db_path):
        return None
    try:
        with sqlite3.connect(db_path) as conn:
            cursor = conn.cursor()
            cols = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
            if 'response_messages' not in cols:
                return None
            select_stream = ', is_stream' if 'is_stream' in cols else ''
            cursor.execute(
                f'SELECT response_messages{select_stream} FROM result ORDER BY start_time, rowid LIMIT 1 OFFSET ?',
                (turn_index,),
            )
            row = cursor.fetchone()
        if not row or not row[0]:
            return None
        chunks = _PlainDataUnpickler(io.BytesIO(base64.b64decode(row[0]))).load()
        is_stream = bool(row[1]) if len(row) > 1 and row[1] is not None else True
        reconstructed = reconstruct_assistant_message(chunks if isinstance(chunks, list) else [], is_stream)
        return _compact_assistant_snapshot(reconstructed)
    except Exception as exc:
        logger.warning(f'Failed to reconstruct model turn {turn_index} from {db_path}: {exc}')
        return None


def load_inline_accuracy_turn(root: str, rel_path: str, run_name: str, turn_index: int) -> dict:
    """Load expected reference and actual model messages for one scored turn (0-based index)."""
    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    report_path = os.path.join(sub_dir, 'inline_accuracy.json')
    if not os.path.isfile(report_path):
        raise PerfArchiveError(f'Inline accuracy report not found for run: {run_name}', 404)
    try:
        with open(report_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as exc:
        raise PerfArchiveError(f'Failed to read inline_accuracy.json: {exc}', 500) from exc

    per_turn = data.get('per_turn') if isinstance(data, dict) else None
    if not isinstance(per_turn, list) or turn_index < 0 or turn_index >= len(per_turn):
        raise PerfArchiveError(f'Turn index out of range: {turn_index}', 404)

    entry = per_turn[turn_index]
    conv_id = str(entry.get('conversation_id', ''))
    turn_num = int(entry.get('turn', 0))
    raw_dataset_turn = entry.get('dataset_turn')
    dataset_turn = int(raw_dataset_turn) if raw_dataset_turn is not None else None
    domain = str(entry.get('domain', 'coding'))
    missing = bool(entry.get('missing', False))

    expected = entry.get('expected_message')
    if expected is None:
        expected = _fallback_expected_from_dataset(sub_dir, conv_id, dataset_turn if dataset_turn is not None else turn_num)

    model = None if missing else entry.get('model_message')
    if not missing and model is None:
        # Only fall back to positional DB lookup when excluded turns did not shift indices.
        if not (data.get('excluded_turns') or []):
            model = _fallback_model_from_db(sub_dir, turn_index)

    return {
        'run': run_name,
        'index': turn_index,
        'conversation_id': conv_id,
        'turn': turn_num,
        'dataset_turn': dataset_turn,
        'domain': domain,
        'missing': missing,
        'expected': expected,
        'model': model,
    }


def delete_run(root: str, rel_path: str) -> None:
    """Delete a perf-run directory under *root*, rejecting unsafe targets.

    Raises :class:`PerfArchiveError` (400) when the path escapes *root*, is the
    root itself, or is not a recognized perf-run directory. Empty parent
    directories left behind (e.g. the CLI ``<timestamp>/`` level) are pruned up
    to, but excluding, *root*.
    """
    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    root_real = os.path.realpath(root)
    if run_dir == root_real:
        raise PerfArchiveError('Refusing to delete the outputs root', 400)
    if not is_run_dir(run_dir):
        raise PerfArchiveError('Not a perf run directory', 400)
    shutil.rmtree(run_dir)
    logger.info(f'Deleted perf run directory: {run_dir}')

    # Prune now-empty ancestors so timestamp/task husks don't accumulate.
    parent = os.path.dirname(run_dir)
    while parent != root_real and parent.startswith(root_real + os.sep):
        try:
            os.rmdir(parent)  # Fails (and stops) when the directory is not empty.
        except OSError:
            break
        parent = os.path.dirname(parent)
