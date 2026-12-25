"""Data loading utilities for perf benchmark HTML reports.

Provides:
  - RunLoader  class: discovers and loads runs from an output directory

Data models (BenchmarkSummary, PercentileResult, RequestRecord, RunData)
are defined in :mod:`evalscope.perf.utils.perf_models` and re-exported here
for backward compatibility.
"""

from __future__ import annotations

import base64
import copy
import io
import json
import os
import pickle
import re
import sqlite3
from typing import Any, Dict, List, Literal, Optional, Tuple

from evalscope.perf.utils.perf_models import BenchmarkSummary, PercentileResult, RequestRecord, RunData
from evalscope.utils.logger import get_logger

# Re-export for backward compatibility
__all__ = [
    'BenchmarkSummary',
    'PercentileResult',
    'RequestRecord',
    'RunData',
    'RunLoader',
]

logger = get_logger()

# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

# Patterns for recognized run directory names
_PARALLEL_RE = re.compile(r'^parallel_(\d+)_number_(\d+)$')
_RATE_RE = re.compile(r'^rate_(-?[\d.]+)_number_(\d+)$')
_RID_TURN_RE = re.compile(r'^(?P<conv>.+)_t(?P<turn>\d+)$')


def _parse_legacy_request_hint(request_raw: Any) -> Tuple[Optional[str], Optional[int], int]:
    """Extract ``(conversation_id, turn_from_rid, msg_step)`` from a stored request JSON string."""
    if not isinstance(request_raw, str) or not request_raw:
        return None, None, 0
    try:
        body = json.loads(request_raw)
    except (json.JSONDecodeError, TypeError):
        return None, None, 0
    if not isinstance(body, dict):
        return None, None, 0

    conv_id: Optional[str] = None
    rid_turn: Optional[int] = None
    rid = body.get('rid')
    if isinstance(rid, str) and rid:
        m = _RID_TURN_RE.match(rid)
        if m:
            conv_id = m.group('conv')
            rid_turn = int(m.group('turn'))
        else:
            conv_id = rid

    msgs = body.get('messages')
    if isinstance(msgs, list):
        asst_count = sum(1 for item in msgs if isinstance(item, dict) and item.get('role') == 'assistant')
        msg_step = asst_count + 1
    else:
        msg_step = 0
    return conv_id, rid_turn, msg_step


def _assign_legacy_trace_metadata(records: List[RequestRecord], raw_requests: List[Any]) -> None:
    """Populate ``trace_id``, ``conversation_id``, and ``turn_index`` for legacy DBs lacking those columns."""
    hints = [_parse_legacy_request_hint(raw) for raw in raw_requests]
    has_rid_turns = any(conv is not None for conv, _, _ in hints)
    if has_rid_turns:
        # Track active trace_id per conversation_id; a non-increasing turn starts a new repeat trace.
        active_trace: Dict[str, Tuple[str, int]] = {}
        conv_repeats: Dict[str, int] = {}
        trace_seq = 0
        for rec, (conv_id, rid_turn, msg_step) in zip(records, hints):
            if rec.trace_id is not None:
                continue
            if conv_id is None:
                continue
            turn_num = rid_turn if rid_turn is not None else (msg_step if msg_step > 0 else 1)
            prev = active_trace.get(conv_id)
            if prev is None or turn_num <= prev[1]:
                conv_repeats[conv_id] = conv_repeats.get(conv_id, 0) + 1
                trace_seq += 1
                rep = conv_repeats[conv_id]
                tid = conv_id if rep == 1 else f'{conv_id}#{rep}'
                active_trace[conv_id] = (tid, turn_num)
            else:
                tid = prev[0]
                active_trace[conv_id] = (tid, turn_num)
            rec.trace_id = tid
            rec.conversation_id = conv_id
            rec.turn_index = turn_num
        return

    # Fallback for non-rid multi-turn runs (e.g. share_gpt_multi_turn / random_multi_turn).
    # Only tag traces if at least one request actually has >1 step (skip single-turn datasets).
    if not any(msg_step > 1 for _, _, msg_step in hints):
        return
    trace_seq = 0
    prev_step = 0
    for rec, (_, _, msg_step) in zip(records, hints):
        if rec.trace_id is not None or msg_step <= 0:
            continue
        if trace_seq == 0 or msg_step <= prev_step:
            trace_seq += 1
        rec.trace_id = f'trace-{trace_seq}'
        rec.turn_index = msg_step
        prev_step = msg_step


class RunLoader:
    """Discovers and loads all benchmark runs from an output directory.

    Recognized sub-directory patterns:

    * ``parallel_<N>_number_<M>`` – closed-loop / fixed-concurrency mode
    * ``rate_<R>_number_<M>``     – open-loop / fixed-rate mode
    """

    @staticmethod
    def load_all(output_dir: str, *, with_requests: bool = True) -> List[RunData]:
        """Walk *output_dir* for run subdirectories and return sorted runs.

        Set *with_requests* to ``False`` to skip reading the per-request SQLite
        DB (``benchmark_data.db``). Summary/percentile metadata is cheap to load,
        so list/detail endpoints that only need aggregates should pass ``False``
        to avoid pulling every historical request row into memory.
        """
        if not os.path.isdir(output_dir):
            return []

        runs: List[RunData] = []
        for entry in sorted(os.listdir(output_dir)):
            run_dir = os.path.join(output_dir, entry)
            if not os.path.isdir(run_dir):
                continue
            if not (_PARALLEL_RE.match(entry) or _RATE_RE.match(entry)):
                continue
            run = RunLoader._load_single(run_dir, entry, with_requests=with_requests)
            if run is not None:
                runs.append(run)

        return sorted(runs, key=lambda r: (r.sort_key, r.number))

    @staticmethod
    def load_run(run_dir: str, dir_name: str, *, with_requests: bool = True) -> Optional[RunData]:
        """Load a single run sub-directory (``parallel_*``/``rate_*``).

        Useful when only one run's per-request data is needed (e.g. a single
        per-request chart) so the sibling runs' DBs stay untouched.
        """
        if not (_PARALLEL_RE.match(dir_name) or _RATE_RE.match(dir_name)):
            return None
        return RunLoader._load_single(run_dir, dir_name, with_requests=with_requests)

    # ── Private helpers ────────────────────────────────────────────────────

    @staticmethod
    def _load_single(run_dir: str, dir_name: str, *, with_requests: bool = True) -> Optional[RunData]:
        summary_dict = RunLoader._load_json(os.path.join(run_dir, 'benchmark_summary.json')) or {}
        percentile_rows = RunLoader._load_json(os.path.join(run_dir, 'benchmark_percentile.json')) or []
        args = RunLoader._load_json(os.path.join(run_dir, 'benchmark_args.json')) or {}
        requests = RunLoader._load_db(run_dir) if with_requests else []

        summary = BenchmarkSummary.from_dict(summary_dict)
        percentiles = (
            PercentileResult.from_list(percentile_rows)
            if isinstance(percentile_rows, list)
            else PercentileResult.from_transposed(percentile_rows)
        )

        m_parallel = _PARALLEL_RE.match(dir_name)
        m_rate = _RATE_RE.match(dir_name)
        if m_parallel:
            parallel = int(m_parallel.group(1))
            number = int(m_parallel.group(2))
            rate = None
        elif m_rate:
            # open-loop mode: parallel has no meaningful value; use 0 as a
            # placeholder.  The real ordering key is the rate field.
            parallel = 0
            number = int(m_rate.group(2))
            rate = float(m_rate.group(1))
        else:
            parallel = summary.concurrency
            number = summary.total_requests
            rate = None

        return RunData(
            dir_name=dir_name,
            parallel=parallel,
            number=number,
            rate=rate,
            summary=summary,
            percentiles=percentiles,
            args=args,
            requests=requests,
        )

    @staticmethod
    def _load_json(path: str):
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                return json.load(fh)
        except Exception:
            return None

    @staticmethod
    def _row_to_record(d: dict) -> RequestRecord:
        """Convert a raw ``result`` DB row dict into a :class:`RequestRecord`.

        The DB stores all latency fields in seconds; they are converted to ms
        here so callers always see millisecond values.
        """
        itl_raw = d.get('inter_token_latencies')
        try:
            itl: List[float] = json.loads(itl_raw) if isinstance(itl_raw, str) else []
        except (json.JSONDecodeError, TypeError):
            itl = []

        fcl = d.get('first_chunk_latency')
        tpot = d.get('time_per_output_token')
        is_stream_raw = d.get('is_stream')
        is_stream = bool(is_stream_raw) if is_stream_raw is not None else None
        raw_first_type = d.get('first_output_type')
        if raw_first_type in ('text', 'reasoning', 'tool_call'):
            first_output_type = raw_first_type
        elif 'response_messages' in d:
            first_output_type = _first_output_type(d.get('response_messages'))
        else:
            first_output_type = None
        raw_turn = d.get('turn_index')
        raw_worker = d.get('worker_id')
        start_t = float(d.get('start_time') or 0)
        end_t = float(d.get('completed_time') or 0)
        raw_latency = d.get('latency')
        if raw_latency is not None:
            latency = float(raw_latency)
        elif end_t > start_t > 0:
            latency = end_t - start_t
        else:
            latency = 0.0
        raw_status = d.get('status_code')
        raw_error = d.get('error')
        raw_decode_err = d.get('decode_errors')
        raw_sse_err = d.get('sse_parse_errors')
        return RequestRecord(
            start_time=start_t,
            completed_time=end_t,
            latency=latency,
            first_chunk_latency=(fcl * 1000) if fcl is not None else None,
            prompt_tokens=int(d.get('prompt_tokens') or 0),
            completion_tokens=int(d.get('completion_tokens') or 0),
            inter_token_latencies=[v * 1000 for v in itl],
            time_per_output_token=(tpot * 1000) if tpot is not None else None,
            success=bool(d.get('success', 0)),
            rowid=d.get('rowid'),
            # None when the server did not report it; never defaulted to 0.
            cached_tokens=d.get('cached_tokens'),
            is_stream=is_stream,
            first_output_type=first_output_type,
            trace_id=d.get('trace_id') if isinstance(d.get('trace_id'), str) and d.get('trace_id') else None,
            conversation_id=(
                d.get('conversation_id')
                if isinstance(d.get('conversation_id'), str) and d.get('conversation_id')
                else None
            ),
            turn_index=int(raw_turn) if raw_turn is not None else None,
            worker_id=int(raw_worker) if raw_worker is not None else None,
            error=raw_error if isinstance(raw_error, str) and raw_error else None,
            status_code=int(raw_status) if raw_status is not None else None,
            decode_errors=int(raw_decode_err) if raw_decode_err is not None else 0,
            sse_parse_errors=int(raw_sse_err) if raw_sse_err is not None else 0,
        )

    # Columns selected for a per-request record (shared by full + paged reads).
    # Optional columns are NOT listed here unconditionally: databases written
    # before they existed do not have them, and reading must never fail on them.
    # Use `_result_columns(cursor)` instead.
    _RESULT_COLUMNS_BASE = (
        'SELECT start_time, completed_time, latency, first_chunk_latency, '
        'prompt_tokens, completion_tokens, inter_token_latencies, '
        'time_per_output_token, success'
    )
    _CACHED_TOKENS_COLUMN = 'cached_tokens'
    _IS_STREAM_COLUMN = 'is_stream'
    _FIRST_OUTPUT_TYPE_COLUMN = 'first_output_type'
    _RESPONSE_MESSAGES_COLUMN = 'response_messages'
    _TRACE_ID_COLUMN = 'trace_id'
    _CONVERSATION_ID_COLUMN = 'conversation_id'
    _TURN_INDEX_COLUMN = 'turn_index'
    _WORKER_ID_COLUMN = 'worker_id'
    _ERROR_COLUMN = 'error'
    _STATUS_CODE_COLUMN = 'status_code'
    _DECODE_ERRORS_COLUMN = 'decode_errors'
    _SSE_PARSE_ERRORS_COLUMN = 'sse_parse_errors'
    _REQUEST_COLUMN = 'request'

    @staticmethod
    def _result_columns(
        cursor: sqlite3.Cursor,
        *,
        include_response_messages: bool = False,
        include_request_fallback: bool = False,
    ) -> str:
        """Return the per-request SELECT list that is valid for this database.

        Optional columns (``cached_tokens``, ``is_stream``, ``first_output_type``,
        ``trace_id``, ``conversation_id``, ``turn_index``, ``worker_id``,
        ``error``, ``status_code``, ``decode_errors``, ``sse_parse_errors``) are
        selected whenever present. ``response_messages`` and ``request`` are only
        pulled as legacy fallbacks on DBs written before those columns existed.
        """
        columns = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
        select = RunLoader._RESULT_COLUMNS_BASE
        for opt_col in (
            RunLoader._CACHED_TOKENS_COLUMN,
            RunLoader._IS_STREAM_COLUMN,
            RunLoader._TRACE_ID_COLUMN,
            RunLoader._CONVERSATION_ID_COLUMN,
            RunLoader._TURN_INDEX_COLUMN,
            RunLoader._WORKER_ID_COLUMN,
            RunLoader._ERROR_COLUMN,
            RunLoader._STATUS_CODE_COLUMN,
            RunLoader._DECODE_ERRORS_COLUMN,
            RunLoader._SSE_PARSE_ERRORS_COLUMN,
        ):
            if opt_col in columns:
                select += f', {opt_col}'
        has_first_type = RunLoader._FIRST_OUTPUT_TYPE_COLUMN in columns
        if has_first_type:
            select += f', {RunLoader._FIRST_OUTPUT_TYPE_COLUMN}'
        elif include_response_messages and RunLoader._RESPONSE_MESSAGES_COLUMN in columns:
            select += f', {RunLoader._RESPONSE_MESSAGES_COLUMN}'
        if (
            include_request_fallback
            and RunLoader._TRACE_ID_COLUMN not in columns
            and RunLoader._REQUEST_COLUMN in columns
        ):
            select += f', {RunLoader._REQUEST_COLUMN}'
        return f'{select} FROM result'

    @staticmethod
    def _load_db(run_dir: str) -> List[RequestRecord]:
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return []

        records: List[RequestRecord] = []
        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(RunLoader._result_columns(cursor))
                for row in cursor.fetchall():
                    records.append(RunLoader._row_to_record(dict(row)))
        except Exception as exc:
            logger.warning(f'Failed to read DB {db_path}: {exc}')

        return records

    @staticmethod
    def load_requests_in_sent_order(
        run_dir: str,
        *,
        include_first_output_type: bool = False,
        include_trace_metadata: bool = False,
    ) -> List[RequestRecord]:
        """Return every request of a run in the order they were sent.

        Requests started at the same moment keep their storage order. Unlike
        ``_load_db``, the row id of each record is set.
        """
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return []

        records: List[RequestRecord] = []
        raw_requests: List[Any] = []
        need_legacy_trace = False
        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                columns = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
                need_legacy_trace = (
                    include_trace_metadata
                    and RunLoader._TRACE_ID_COLUMN not in columns
                    and RunLoader._REQUEST_COLUMN in columns
                )
                select = RunLoader._result_columns(
                    cursor,
                    include_response_messages=include_first_output_type,
                    include_request_fallback=need_legacy_trace,
                ).replace('SELECT ', 'SELECT rowid, ', 1)
                cursor.execute(f'{select} ORDER BY start_time, rowid')
                for row in cursor.fetchall():
                    d = dict(row)
                    records.append(RunLoader._row_to_record(d))
                    if need_legacy_trace:
                        raw_requests.append(d.get(RunLoader._REQUEST_COLUMN))
        except Exception as exc:
            logger.warning(f'Failed to read DB {db_path}: {exc}')

        if need_legacy_trace and records:
            _assign_legacy_trace_metadata(records, raw_requests)

        return records

    @staticmethod
    def _status_filter(status: Optional[str]) -> str:
        """Return the SQL WHERE clause for a 'success'|'failed'|None *status*."""
        if status == 'success':
            return ' WHERE success = 1'
        if status == 'failed':
            return ' WHERE success = 0'
        return ''

    @staticmethod
    def count_requests(run_dir: str) -> int:
        """Return the number of per-request rows in ``benchmark_data.db`` (0 if none).

        Runs a ``SELECT COUNT(*)`` so no request rows are materialised in memory.
        """
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return 0
        try:
            with sqlite3.connect(db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('SELECT COUNT(*) FROM result')
                row = cursor.fetchone()
                return int(row[0]) if row else 0
        except Exception as exc:
            logger.warning(f'Failed to count DB {db_path}: {exc}')
            return 0

    @staticmethod
    def has_cached_tokens(run_dir: str) -> bool:
        """Return whether any request of this run carries a server-reported cached-token count.

        False for databases without the ``cached_tokens`` column and for runs
        where the server never reported it. The dashboard uses this to decide
        whether to show the cache column at all, so it is evaluated for the
        whole run rather than per page (otherwise the column would appear and
        disappear while paging).
        """
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return False
        try:
            with sqlite3.connect(db_path) as conn:
                cursor = conn.cursor()
                columns = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
                if RunLoader._CACHED_TOKENS_COLUMN not in columns:
                    return False
                cursor.execute(
                    f'SELECT EXISTS(SELECT 1 FROM result WHERE {RunLoader._CACHED_TOKENS_COLUMN} IS NOT NULL)'
                )
                row = cursor.fetchone()
                return bool(row and row[0])
        except Exception as exc:
            logger.warning(f'Failed to check cached tokens in DB {db_path}: {exc}')
            return False

    @staticmethod
    def count_request_samples(run_dir: str) -> Optional[dict]:
        """Count total, successful, and successful streaming requests."""
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return None
        try:
            with sqlite3.connect(db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    'SELECT COUNT(*), '
                    'SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END), '
                    'SUM(CASE WHEN success = 1 AND is_stream = 1 THEN 1 ELSE 0 END) '
                    'FROM result'
                )
                row = cursor.fetchone()
                if row is None:
                    return None
                return {
                    'total': int(row[0] or 0),
                    'successful': int(row[1] or 0),
                    'stream_successful': int(row[2] or 0),
                }
        except Exception as exc:
            logger.warning(f'Failed to count request samples in {db_path}: {exc}')
            return None

    @staticmethod
    def query_requests(
        run_dir: str,
        *,
        status: Optional[str] = None,
        trace_id: Optional[str] = None,
        offset: int = 0,
        limit: Optional[int] = 50,
    ) -> Tuple[List[RequestRecord], int]:
        """Return a page of request records plus the total matching count.

        Ordered by sent time (``start_time, rowid``) so table row numbers match
        the per-request charts. Uses SQL ``LIMIT``/``OFFSET`` when *limit* is set
        (pass ``limit=None`` to fetch all matching rows, e.g. for CSV export).
        *status* may be ``'success'``, ``'failed'`` or ``None`` (no filter).
        *trace_id* narrows rows to a single trace (using SQL when ``trace_id`` is
        stored as a column, or falling back to inferred trace metadata on legacy DBs).
        """
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return [], 0

        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                columns = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
                has_trace_col = RunLoader._TRACE_ID_COLUMN in columns

                if trace_id and not has_trace_col:
                    all_records = RunLoader.load_requests_in_sent_order(run_dir, include_trace_metadata=True)
                    filtered = [
                        r
                        for r in all_records
                        if r.trace_id == trace_id
                        and (status != 'success' or r.success)
                        and (status != 'failed' or not r.success)
                    ]
                    filtered.sort(key=lambda r: (r.start_time, r.rowid or 0))
                    sliced = filtered[offset:] if limit is None else filtered[offset : offset + limit]
                    return sliced, len(filtered)

                clauses: List[str] = []
                params: List[Any] = []
                if status == 'success':
                    clauses.append('success = 1')
                elif status == 'failed':
                    clauses.append('success = 0')
                if trace_id and has_trace_col:
                    clauses.append(f'{RunLoader._TRACE_ID_COLUMN} = ?')
                    params.append(trace_id)
                where = f" WHERE {' AND '.join(clauses)}" if clauses else ''

                cursor.execute(f'SELECT COUNT(*) FROM result{where}', params)
                count_row = cursor.fetchone()
                total = int(count_row[0]) if count_row else 0
                need_legacy_trace = (not has_trace_col) and (RunLoader._REQUEST_COLUMN in columns)
                select = RunLoader._result_columns(
                    cursor,
                    include_request_fallback=need_legacy_trace,
                ).replace('SELECT ', 'SELECT rowid, ', 1)
                order_by = 'start_time, rowid' if 'start_time' in columns else 'rowid'
                if limit is None:
                    if offset > 0:
                        cursor.execute(f'{select}{where} ORDER BY {order_by} LIMIT -1 OFFSET ?', [*params, offset])
                    else:
                        cursor.execute(f'{select}{where} ORDER BY {order_by}', params)
                else:
                    cursor.execute(f'{select}{where} ORDER BY {order_by} LIMIT ? OFFSET ?', [*params, limit, offset])
                records: List[RequestRecord] = []
                raw_requests: List[Any] = []
                for row in cursor.fetchall():
                    d = dict(row)
                    records.append(RunLoader._row_to_record(d))
                    if need_legacy_trace:
                        raw_requests.append(d.get(RunLoader._REQUEST_COLUMN))
        except Exception as exc:
            logger.warning(f'Failed to query DB {db_path}: {exc}')
            return [], 0

        if need_legacy_trace and records:
            # For paged legacy queries, extract conversation_id / turn_index from rid directly.
            for rec, raw in zip(records, raw_requests):
                conv_id, rid_turn, msg_step = _parse_legacy_request_hint(raw)
                if conv_id is not None:
                    rec.conversation_id = conv_id
                    rec.trace_id = conv_id
                    rec.turn_index = rid_turn if rid_turn is not None else (msg_step if msg_step > 0 else None)
                elif msg_step > 1:
                    rec.turn_index = msg_step

        return records, total

    @staticmethod
    def load_request_dialogue(run_dir: str, rowid: int) -> Optional[Dict[str, Any]]:
        """Return what was said in and to one request.

        ``{'index', 'messages', 'reply'}``: the request's position in the table, the
        messages sent with it, and the text the model replied with. The reply is
        read from the stored response chunks and is ``''`` when none was stored
        (a failed request).

        ``None`` when there is nothing to read: no request database, no such row,
        or a database from before the request text was stored.
        """
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return None
        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                columns = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
                if not {'request', 'response_messages'} <= columns:
                    return None
                select_cols = ['request', 'response_messages']
                for opt_col in (
                    'prompt_tokens',
                    'cached_tokens',
                    'completion_tokens',
                    'success',
                    'latency',
                    'start_time',
                    'completed_time',
                    'error',
                    'status_code',
                    'decode_errors',
                    'sse_parse_errors',
                    'trace_id',
                    'conversation_id',
                    'turn_index',
                ):
                    if opt_col in columns:
                        select_cols.append(opt_col)
                cursor.execute(f"SELECT {', '.join(select_cols)} FROM result WHERE rowid = ?", (rowid,))
                row = cursor.fetchone()
                if row is not None:
                    if 'start_time' in columns and row['start_time'] is not None:
                        cursor.execute(
                            'SELECT COUNT(*) FROM result WHERE start_time < ? OR (start_time = ? AND rowid <= ?)',
                            (row['start_time'], row['start_time'], rowid),
                        )
                    else:
                        cursor.execute('SELECT COUNT(*) FROM result WHERE rowid <= ?', (rowid,))
                    count_row = cursor.fetchone()
                else:
                    count_row = None
        except Exception as exc:
            logger.warning(f'Failed to read request {rowid} from DB {db_path}: {exc}')
            return None
        if row is None:
            return None

        messages: List[Any] = []
        request_body: Optional[Dict[str, Any]] = None
        try:
            body = json.loads(row['request']) if row['request'] else None
        except (json.JSONDecodeError, TypeError):
            body = None
        # A request that carried no chat messages (a bare prompt) has no dialogue.
        if isinstance(body, dict):
            request_body = body
            if isinstance(body.get('messages'), list):
                messages = body['messages']

        reply_message = _reply_message(row['response_messages'])
        reply_text = reply_message.get('content', '') if isinstance(reply_message, dict) else ''
        row_keys = set(row.keys())
        raw_lat = row['latency'] if 'latency' in row_keys else None
        st = float(row['start_time'] or 0) if 'start_time' in row_keys else 0.0
        et = float(row['completed_time'] or 0) if 'completed_time' in row_keys else 0.0
        latency_s = float(raw_lat) if raw_lat is not None else ((et - st) if et > st > 0 else None)
        return {
            'index': int(count_row[0]) if count_row else 0,
            'messages': messages,
            'reply': reply_text,
            'reply_message': reply_message,
            'request_body': request_body,
            'prompt_tokens': row['prompt_tokens'] if 'prompt_tokens' in row_keys else None,
            'cached_tokens': row['cached_tokens'] if 'cached_tokens' in row_keys else None,
            'completion_tokens': row['completion_tokens'] if 'completion_tokens' in row_keys else None,
            'success': bool(row['success']) if 'success' in row_keys and row['success'] is not None else None,
            'latency_s': round(latency_s, 3) if latency_s is not None else None,
            'error': row['error'] if 'error' in row_keys and isinstance(row['error'], str) and row['error'] else None,
            'status_code': int(row['status_code']) if 'status_code' in row_keys and row['status_code'] is not None else None,
            'decode_errors': int(row['decode_errors']) if 'decode_errors' in row_keys and row['decode_errors'] else 0,
            'sse_parse_errors': int(row['sse_parse_errors']) if 'sse_parse_errors' in row_keys and row['sse_parse_errors'] else 0,
            'trace_id': row['trace_id'] if 'trace_id' in row_keys and isinstance(row['trace_id'], str) and row['trace_id'] else None,
            'conversation_id': (
                row['conversation_id']
                if 'conversation_id' in row_keys and isinstance(row['conversation_id'], str) and row['conversation_id']
                else None
            ),
            'turn_index': int(row['turn_index']) if 'turn_index' in row_keys and row['turn_index'] is not None else None,
        }

    @staticmethod
    def load_trace_requests_up_to(run_dir: str, rowid: int) -> Optional[Dict[str, Any]]:
        """Load the target request dialogue plus all preceding request bodies of its trace (L1).

        When ``trace_id`` is recorded on the target row, every stored turn of that trace
        up to and including ``rowid`` is returned verbatim in turn/sent order. When the DB
        predates ``trace_id``, multi-turn progressive prefixes are synthesized from the
        target's ``messages`` list so L1 still works seamlessly.
        """
        stored = RunLoader.load_request_dialogue(run_dir, rowid)
        if stored is None:
            return None
        target_body = stored.get('request_body')
        if not isinstance(target_body, dict) or not isinstance(target_body.get('messages'), list):
            return None

        turn_bodies: List[Dict[str, Any]] = []
        turn_replies: List[Optional[Dict[str, Any]]] = []
        trace_id = stored.get('trace_id')
        db_path = os.path.join(run_dir, 'benchmark_data.db')

        if trace_id and os.path.exists(db_path):
            try:
                with sqlite3.connect(db_path) as conn:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    columns = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
                    if {'request', 'trace_id'} <= columns:
                        has_resp_col = 'response_messages' in columns
                        order_parts: List[str] = []
                        if 'turn_index' in columns:
                            order_parts.append('CASE WHEN turn_index IS NULL THEN 1 ELSE 0 END')
                            order_parts.append('turn_index')
                        if 'start_time' in columns:
                            order_parts.append('start_time')
                        order_parts.append('rowid')
                        order_sql = ', '.join(order_parts)
                        sel_cols = 'rowid, request, response_messages' if has_resp_col else 'rowid, request'
                        cursor.execute(
                            f'SELECT {sel_cols} FROM result WHERE trace_id = ? ORDER BY {order_sql}',
                            (trace_id,),
                        )
                        reached_target = False
                        for row in cursor.fetchall():
                            try:
                                body = json.loads(row['request']) if row['request'] else None
                            except (json.JSONDecodeError, TypeError):
                                body = None
                            if isinstance(body, dict) and isinstance(body.get('messages'), list):
                                turn_bodies.append(body)
                                reply_msg = _reply_message(row['response_messages']) if has_resp_col else None
                                turn_replies.append(reply_msg)
                            if int(row['rowid']) == int(rowid):
                                reached_target = True
                                break
                        if not reached_target:
                            turn_bodies = []
                            turn_replies = []
            except Exception as exc:
                logger.warning(f'Failed to read trace requests for row {rowid} from {db_path}: {exc}')
                turn_bodies = []
                turn_replies = []

        if not turn_bodies:
            # Fallback for single-turn or legacy DBs without trace_id: reconstruct progressive
            # prefixes at every assistant boundary inside target_body['messages'].
            msgs = target_body['messages']
            assistant_indices = [i for i, m in enumerate(msgs) if isinstance(m, dict) and m.get('role') == 'assistant']
            for cutoff in assistant_indices:
                if cutoff <= 0:
                    continue
                prefix_body = copy.deepcopy(target_body)
                prefix_body['messages'] = msgs[:cutoff]
                turn_bodies.append(prefix_body)
                turn_replies.append(None)
            turn_bodies.append(target_body)
            turn_replies.append(stored.get('reply_message'))

        args = RunLoader._load_json(os.path.join(run_dir, 'benchmark_args.json')) or {}
        dataset_name = str(args.get('dataset') or '').strip().lower()
        is_fixed_history = dataset_name == 'agentic_replay_verified'

        return {
            **stored,
            'turn_bodies': turn_bodies,
            'turn_replies': turn_replies,
            'has_trace_l1': len(turn_bodies) > 1,
            'has_trace_l2': is_fixed_history and any(isinstance(r, dict) for r in turn_replies[:-1]),
        }


# ---------------------------------------------------------------------------
# Stored dialogue of a request
# ---------------------------------------------------------------------------

# The response of a request is stored as pickled, base64-encoded data. Unpickling runs
# whatever the stream names, so only plain containers and values are accepted here.
_PLAIN_PICKLE_TYPES = frozenset(
    {
        ('builtins', name)
        for name in (
            'dict',
            'list',
            'tuple',
            'set',
            'frozenset',
            'str',
            'int',
            'float',
            'complex',
            'bool',
            'bytes',
            'bytearray',
        )
    }
) | {('collections', 'OrderedDict'), ('codecs', 'encode')}


class _PlainDataUnpickler(pickle.Unpickler):
    """Unpickler that refuses anything but plain containers and values."""

    def find_class(self, module: str, name: str) -> Any:
        if (module, name) not in _PLAIN_PICKLE_TYPES:
            raise pickle.UnpicklingError(f'refusing to load {module}.{name}')
        return super().find_class(module, name)


def _first_output_type(encoded: Optional[str]) -> Optional[Literal['text', 'reasoning', 'tool_call']]:
    """Classify the first non-empty output chunk of a stored OpenAI response.

    Inspects standard OpenAI SSE ``delta`` (or non-stream ``message`` / ``text``)
    fields in arrival order and returns ``'text'``, ``'reasoning'``, or
    ``'tool_call'``. Returns ``None`` when no output chunk is found.
    """
    if not encoded:
        return None
    try:
        chunks = _PlainDataUnpickler(io.BytesIO(base64.b64decode(encoded))).load()
    except Exception:
        return None
    for raw in chunks if isinstance(chunks, list) else []:
        chunk = raw
        if isinstance(chunk, str):
            try:
                chunk = json.loads(chunk)
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(chunk, dict):
            continue
        choices = chunk.get('choices')
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            continue
        first = choices[0]
        if isinstance(first.get('text'), str) and first['text']:
            return 'text'
        for holder in (first.get('delta'), first.get('message')):
            if not isinstance(holder, dict):
                continue
            content = holder.get('content')
            if (isinstance(content, str) and content) or (isinstance(content, list) and content):
                return 'text'
            reasoning = holder.get('reasoning_content') or holder.get('reasoning')
            if isinstance(reasoning, str) and reasoning:
                return 'reasoning'
            reasoning_details = holder.get('reasoning_details')
            if isinstance(reasoning_details, list) and any(
                isinstance(detail, dict)
                and any(isinstance(detail.get(key), str) and detail[key] for key in ('text', 'summary'))
                for detail in reasoning_details
            ):
                return 'reasoning'
            if holder.get('tool_calls') or holder.get('function_call'):
                return 'tool_call'
    return None


def _reply_message(encoded: Optional[str]) -> Optional[Dict[str, Any]]:
    """Reconstruct the structured assistant reply from stored response chunks.

    Reads both streaming SSE chunks (``choices[0].delta``) and complete answers
    (``choices[0].message``), assembling ``content``, ``reasoning_content``, and
    ``tool_calls``. Returns ``None`` when no output was stored.
    """
    if not encoded:
        return None
    try:
        chunks = _PlainDataUnpickler(io.BytesIO(base64.b64decode(encoded))).load()
    except Exception:
        return None
    if not isinstance(chunks, list):
        return None

    content_parts: List[str] = []
    reasoning_parts: List[str] = []
    tool_calls_by_index: Dict[int, Dict[str, Any]] = {}
    complete_tool_calls: Optional[List[Dict[str, Any]]] = None

    for raw in chunks:
        chunk = raw
        if isinstance(chunk, str):
            try:
                chunk = json.loads(chunk)
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(chunk, dict):
            continue
        choices = chunk.get('choices')
        first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}

        delta = first.get('delta')
        message = first.get('message')
        holder = delta if isinstance(delta, dict) else (message if isinstance(message, dict) else None)
        if holder is None:
            continue

        content = holder.get('content')
        if isinstance(content, str) and content:
            content_parts.append(content)

        reasoning = holder.get('reasoning_content')
        if not isinstance(reasoning, str) or not reasoning:
            reasoning = holder.get('reasoning')
        if isinstance(reasoning, str) and reasoning:
            reasoning_parts.append(reasoning)

        raw_calls = holder.get('tool_calls')
        if isinstance(raw_calls, list) and raw_calls:
            if holder is message:
                complete_tool_calls = [tc for tc in raw_calls if isinstance(tc, dict)]
            else:
                for tc in raw_calls:
                    if not isinstance(tc, dict):
                        continue
                    idx = tc.get('index')
                    if not isinstance(idx, int):
                        idx = len(tool_calls_by_index)
                    entry = tool_calls_by_index.setdefault(
                        idx,
                        {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}},
                    )
                    if isinstance(tc.get('id'), str) and tc['id']:
                        entry['id'] = tc['id']
                    if isinstance(tc.get('type'), str) and tc['type']:
                        entry['type'] = tc['type']
                    fn = tc.get('function')
                    if isinstance(fn, dict):
                        if isinstance(fn.get('name'), str) and fn['name']:
                            entry['function']['name'] += fn['name']
                        if isinstance(fn.get('arguments'), str) and fn['arguments']:
                            entry['function']['arguments'] += fn['arguments']

    content_text = ''.join(content_parts)
    reasoning_text = ''.join(reasoning_parts)
    ordered_calls = (
        complete_tool_calls
        if complete_tool_calls
        else [tool_calls_by_index[idx] for idx in sorted(tool_calls_by_index)]
    )

    if not content_text and not reasoning_text and not ordered_calls:
        return None

    result: Dict[str, Any] = {'role': 'assistant', 'content': content_text}
    if reasoning_text:
        result['reasoning_content'] = reasoning_text
    if ordered_calls:
        result['tool_calls'] = ordered_calls
    return result


def _reply_text(encoded: Optional[str]) -> str:
    """Return the text the model replied with, joined from the stored response chunks.

    Both streamed chunks (``delta``) and complete answers (``message``) are read.
    Anything that cannot be read as plain data yields an empty string.
    """
    msg = _reply_message(encoded)
    return msg.get('content', '') if isinstance(msg, dict) else ''


def _stringify_content(content: Any) -> str:
    if content is None:
        return ''
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)


def normalize_conversation_message(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Normalize a raw OpenAI message dict into a compact display-ready shape."""
    if not isinstance(message, dict):
        return None
    role = message.get('role')
    if role not in ('system', 'user', 'assistant', 'tool'):
        return None

    out: Dict[str, Any] = {'role': role}
    if 'content' in message and message['content'] is not None:
        out['content'] = _stringify_content(message['content'])
    elif role != 'assistant':
        out['content'] = ''

    reasoning = message.get('reasoning_content')
    if not isinstance(reasoning, str) or not reasoning:
        reasoning = message.get('reasoning')
    if isinstance(reasoning, str) and reasoning:
        out['reasoning_content'] = reasoning

    tool_calls = message.get('tool_calls')
    if isinstance(tool_calls, list) and tool_calls:
        out['tool_calls'] = [tc for tc in tool_calls if isinstance(tc, dict)]

    tool_call_id = message.get('tool_call_id')
    if isinstance(tool_call_id, str) and tool_call_id:
        out['tool_call_id'] = tool_call_id

    name = message.get('name')
    if isinstance(name, str) and name:
        out['name'] = name

    return out


def is_agentic_dialogue(
    messages: List[Any],
    reply_message: Optional[Dict[str, Any]] = None,
    request_body: Optional[Dict[str, Any]] = None,
) -> bool:
    """Return True when a request carries tool definitions, tool results, or tool calls."""
    if isinstance(request_body, dict) and isinstance(request_body.get('tools'), list) and request_body['tools']:
        return True
    if isinstance(reply_message, dict) and reply_message.get('tool_calls'):
        return True
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get('role') == 'tool' or message.get('tool_calls'):
            return True
    return False


def extract_tool_names(request_body: Optional[Dict[str, Any]]) -> List[str]:
    """Return declared OpenAI tool function names from a stored request body."""
    if not isinstance(request_body, dict):
        return []
    tools = request_body.get('tools')
    if not isinstance(tools, list):
        return []
    names: List[str] = []
    for item in tools:
        if not isinstance(item, dict):
            continue
        fn = item.get('function')
        name = fn.get('name') if isinstance(fn, dict) else item.get('name')
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return names


def agentic_previous_step(messages: List[Any]) -> Tuple[List[Dict[str, Any]], int, int]:
    """Return ``(previous_step_messages, step_index, omitted_messages)`` for an agentic request.

    Splits at the last historical ``assistant`` message so callers see the exact
    previous assistant action plus all trailing ``tool`` / ``user`` messages that
    triggered this request. On step 1 (no prior assistant message), returns the
    non-system initial prompt messages.
    """
    valid = [m for m in messages if isinstance(m, dict)]
    assistant_indices = [i for i, m in enumerate(valid) if m.get('role') == 'assistant']
    step_index = len(assistant_indices) + 1

    if assistant_indices:
        cutoff = assistant_indices[-1]
        raw_slice = valid[cutoff:]
    else:
        non_system = [m for m in valid if m.get('role') != 'system']
        raw_slice = non_system if non_system else valid

    step_messages = [
        norm for m in raw_slice if (norm := normalize_conversation_message(m)) is not None
    ]
    omitted = max(0, len(valid) - len(raw_slice))
    return step_messages, step_index, omitted


def _sanitize_repro_request(
    body: Dict[str, Any],
    *,
    strip_model: bool = False,
    force_one_token: bool = False,
) -> Dict[str, Any]:
    """Normalize a stored OpenAI request body for KV-cache reproduction."""
    req = copy.deepcopy(body)
    # Strip EvalScope's internal request tracking id so strict OpenAI servers accept the body.
    req.pop('rid', None)
    if strip_model:
        req.pop('model', None)
    if force_one_token:
        req['max_tokens'] = 1
        if 'max_completion_tokens' in req:
            req['max_completion_tokens'] = 1
    return req


def build_kv_repro_requests(
    request_body: Optional[Dict[str, Any]],
    *,
    strip_model: bool = False,
) -> Optional[Dict[str, Any]]:
    """Build an L0 2-step OpenAI JSONL reproduction payload (KV-cache warmup + target).

    Line 1 (warmup, omitted on step 1) sends the exact message prefix up to the
    last historical assistant message with identical ``tools`` / template kwargs
    and ``max_tokens=1`` to populate prefix KV cache. Line 2 (target) sends the
    full original request body.
    """
    if not isinstance(request_body, dict) or not isinstance(request_body.get('messages'), list):
        return None

    target = _sanitize_repro_request(request_body, strip_model=strip_model, force_one_token=False)
    msgs = target['messages']
    assistant_indices = [i for i, m in enumerate(msgs) if isinstance(m, dict) and m.get('role') == 'assistant']

    requests: List[Dict[str, Any]] = []
    warmup_count = 0
    warmup_message_count = 0
    if assistant_indices and assistant_indices[-1] > 0:
        cutoff = assistant_indices[-1]
        warmup = _sanitize_repro_request(request_body, strip_model=strip_model, force_one_token=True)
        warmup['messages'] = copy.deepcopy(msgs[:cutoff])
        requests.append(warmup)
        warmup_count = 1
        warmup_message_count = len(warmup['messages'])

    requests.append(target)
    jsonl = '\n'.join(json.dumps(req, ensure_ascii=False) for req in requests)
    return {
        'level': 'l0',
        'has_warmup': warmup_count > 0,
        'warmup_count': warmup_count,
        'warmup_message_count': warmup_message_count,
        'target_message_count': len(msgs),
        'line_count': len(requests),
        'requests': requests,
        'jsonl': jsonl,
    }


def build_kv_repro_l1_requests(
    turn_bodies: List[Dict[str, Any]],
    *,
    strip_model: bool = False,
) -> Optional[Dict[str, Any]]:
    """Build an L1 full-trace OpenAI JSONL reproduction payload (Turns 1..k).

    Turns ``1..k-1`` are replayed sequentially with ``max_tokens=1`` so the server
    builds prefix KV / Mamba state through the exact same per-turn incremental
    prefill shapes as the original run. Turn ``k`` (the last entry) keeps its
    original generation parameters untouched.
    """
    valid = [b for b in turn_bodies if isinstance(b, dict) and isinstance(b.get('messages'), list)]
    if not valid:
        return None

    requests: List[Dict[str, Any]] = []
    for idx, body in enumerate(valid):
        is_target = idx == len(valid) - 1
        requests.append(_sanitize_repro_request(body, strip_model=strip_model, force_one_token=not is_target))

    warmup_count = max(0, len(requests) - 1)
    warmup_message_count = len(requests[-2]['messages']) if len(requests) > 1 else 0
    target_message_count = len(requests[-1]['messages'])
    jsonl = '\n'.join(json.dumps(req, ensure_ascii=False) for req in requests)
    return {
        'level': 'l1',
        'has_warmup': warmup_count > 0,
        'warmup_count': warmup_count,
        'warmup_message_count': warmup_message_count,
        'target_message_count': target_message_count,
        'line_count': len(requests),
        'seeded_reply_count': 0,
        'requests': requests,
        'jsonl': jsonl,
    }


def build_kv_repro_l2_requests(
    turn_bodies: List[Dict[str, Any]],
    turn_replies: List[Optional[Dict[str, Any]]],
    *,
    strip_model: bool = False,
) -> Optional[Dict[str, Any]]:
    """Build an L2 full-trace + side-branch OpenAI JSONL reproduction payload (Turns 1..k + M).

    For each preceding turn ``i`` in ``1..k-1``, appends the turn's actual recorded
    assistant reply ``M_i`` to ``messages`` with ``max_tokens=1`` so the server seeds
    both the shared prefix trunk AND each turn's diverged ``M_i`` KV-cache side branch
    via fast prefill without waiting for full decode. Turn ``k`` (the target) keeps its
    original ``messages`` and generation parameters untouched.
    """
    valid_pairs: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []
    for idx, body in enumerate(turn_bodies):
        if isinstance(body, dict) and isinstance(body.get('messages'), list):
            reply = turn_replies[idx] if idx < len(turn_replies) else None
            valid_pairs.append((body, reply if isinstance(reply, dict) else None))
    if not valid_pairs:
        return None

    requests: List[Dict[str, Any]] = []
    seeded_reply_count = 0
    for idx, (body, reply) in enumerate(valid_pairs):
        is_target = idx == len(valid_pairs) - 1
        req = _sanitize_repro_request(body, strip_model=strip_model, force_one_token=not is_target)
        if not is_target and reply is not None:
            req['messages'].append(copy.deepcopy(reply))
            seeded_reply_count += 1
        requests.append(req)

    warmup_count = max(0, len(requests) - 1)
    warmup_message_count = len(requests[-2]['messages']) if len(requests) > 1 else 0
    target_message_count = len(requests[-1]['messages'])
    jsonl = '\n'.join(json.dumps(req, ensure_ascii=False) for req in requests)
    return {
        'level': 'l2',
        'has_warmup': warmup_count > 0,
        'warmup_count': warmup_count,
        'warmup_message_count': warmup_message_count,
        'target_message_count': target_message_count,
        'line_count': len(requests),
        'seeded_reply_count': seeded_reply_count,
        'requests': requests,
        'jsonl': jsonl,
    }


def last_two_turns(messages: List[Any], reply: str) -> List[Dict[str, str]]:
    """Return the last two turns of a conversation as user / assistant messages.

    A turn is the user messages up to the next assistant message. What a request
    sent ends with the user messages of its last turn, so the answer to that turn is
    *reply*. System and tool messages are left out.
    """

    def text(content: Any) -> str:
        if content is None:
            return ''
        return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)

    turns: List[Dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict) or 'content' not in message:
            continue
        role = message.get('role')
        if role == 'user':
            turns.append({'user': [text(message['content'])], 'answer': None})
        elif role == 'assistant' and turns:
            turns[-1]['answer'] = text(message['content'])

    window: List[Dict[str, str]] = []
    for number, turn in enumerate(turns):
        if number < len(turns) - 2:
            continue
        window.extend({'role': 'user', 'content': content} for content in turn['user'])
        answer = reply if number == len(turns) - 1 and reply else turn['answer']
        if answer is not None:
            window.append({'role': 'assistant', 'content': answer})
    return window
