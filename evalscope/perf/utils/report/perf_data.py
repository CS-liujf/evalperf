"""Data loading utilities for perf benchmark HTML reports.

Provides:
  - RunLoader  class: discovers and loads runs from an output directory

Data models (BenchmarkSummary, PercentileResult, RequestRecord, RunData)
are defined in :mod:`evalscope.perf.utils.perf_models` and re-exported here
for backward compatibility.
"""

from __future__ import annotations

import base64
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
        return RequestRecord(
            start_time=float(d.get('start_time') or 0),
            completed_time=float(d.get('completed_time') or 0),
            latency=float(d.get('latency') or 0),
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

    @staticmethod
    def _result_columns(cursor: sqlite3.Cursor, *, include_response_messages: bool = False) -> str:
        """Return the per-request SELECT list that is valid for this database.

        Optional columns (``cached_tokens``, ``is_stream``, ``first_output_type``)
        are selected whenever present. ``response_messages`` is only pulled as a
        legacy fallback when ``include_response_messages`` is requested on a DB
        written before ``first_output_type`` was stored directly, avoiding costly
        blob reads on newer runs.
        """
        columns = {row[1] for row in cursor.execute('PRAGMA table_info(result)')}
        select = RunLoader._RESULT_COLUMNS_BASE
        if RunLoader._CACHED_TOKENS_COLUMN in columns:
            select += f', {RunLoader._CACHED_TOKENS_COLUMN}'
        if RunLoader._IS_STREAM_COLUMN in columns:
            select += f', {RunLoader._IS_STREAM_COLUMN}'
        has_first_type = RunLoader._FIRST_OUTPUT_TYPE_COLUMN in columns
        if has_first_type:
            select += f', {RunLoader._FIRST_OUTPUT_TYPE_COLUMN}'
        elif include_response_messages and RunLoader._RESPONSE_MESSAGES_COLUMN in columns:
            select += f', {RunLoader._RESPONSE_MESSAGES_COLUMN}'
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
    ) -> List[RequestRecord]:
        """Return every request of a run in the order they were sent.

        Requests started at the same moment keep their storage order. Unlike
        ``_load_db``, the row id of each record is set.
        """
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return []

        records: List[RequestRecord] = []
        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                select = RunLoader._result_columns(
                    cursor, include_response_messages=include_first_output_type
                ).replace('SELECT ', 'SELECT rowid, ', 1)
                cursor.execute(f'{select} ORDER BY start_time, rowid')
                for row in cursor.fetchall():
                    records.append(RunLoader._row_to_record(dict(row)))
        except Exception as exc:
            logger.warning(f'Failed to read DB {db_path}: {exc}')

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
        offset: int = 0,
        limit: int = 50,
    ) -> Tuple[List[RequestRecord], int]:
        """Return a page of request records plus the total matching count.

        Uses SQL ``LIMIT``/``OFFSET`` (ordered by ``rowid``) and a ``COUNT(*)`` so
        only the requested page is read into memory instead of the whole table.
        *status* may be ``'success'``, ``'failed'`` or ``None`` (no filter).
        """
        db_path = os.path.join(run_dir, 'benchmark_data.db')
        if not os.path.exists(db_path):
            return [], 0

        where = RunLoader._status_filter(status)
        records: List[RequestRecord] = []
        total = 0
        try:
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(f'SELECT COUNT(*) FROM result{where}')
                count_row = cursor.fetchone()
                total = int(count_row[0]) if count_row else 0
                select = RunLoader._result_columns(cursor).replace('SELECT ', 'SELECT rowid, ', 1)
                cursor.execute(f'{select}{where} ORDER BY rowid LIMIT ? OFFSET ?', (limit, offset))
                for row in cursor.fetchall():
                    records.append(RunLoader._row_to_record(dict(row)))
        except Exception as exc:
            logger.warning(f'Failed to query DB {db_path}: {exc}')
            return [], 0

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
                cursor.execute('SELECT COUNT(*) FROM result WHERE rowid <= ?', (rowid,))
                count_row = cursor.fetchone()
                cursor.execute('SELECT request, response_messages FROM result WHERE rowid = ?', (rowid,))
                row = cursor.fetchone()
        except Exception as exc:
            logger.warning(f'Failed to read request {rowid} from DB {db_path}: {exc}')
            return None
        if row is None:
            return None

        messages: List[Any] = []
        try:
            body = json.loads(row['request']) if row['request'] else None
        except (json.JSONDecodeError, TypeError):
            body = None
        # A request that carried no chat messages (a bare prompt) has no dialogue.
        if isinstance(body, dict) and isinstance(body.get('messages'), list):
            messages = body['messages']
        return {
            'index': int(count_row[0]) if count_row else 0,
            'messages': messages,
            'reply': _reply_text(row['response_messages']),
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


def _reply_text(encoded: Optional[str]) -> str:
    """Return the text the model replied with, joined from the stored response chunks.

    Both streamed chunks (``delta``) and complete answers (``message``) are read.
    Anything that cannot be read as plain data yields an empty string.
    """
    if not encoded:
        return ''
    try:
        chunks = _PlainDataUnpickler(io.BytesIO(base64.b64decode(encoded))).load()
    except Exception:
        return ''
    parts: List[str] = []
    for chunk in chunks if isinstance(chunks, list) else []:
        choices = chunk.get('choices') if isinstance(chunk, dict) else None
        first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        for holder in (first.get('delta'), first.get('message')):
            if isinstance(holder, dict) and isinstance(holder.get('content'), str):
                parts.append(holder['content'])
                break
    return ''.join(parts)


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
