"""On-demand, web-triggered LLM-as-a-Judge scoring for inline agentic coding turns.

This module is intentionally scoped to the service layer (invoked only from the
``Inline Accuracy`` card on the web report page). It never runs on the benchmark
hot path and never modifies ``inline_accuracy.json``. Results are persisted
atomically to ``<run_dir>/inline_ai_judge.json`` (without ever storing API keys)
and merged per ``(conversation_id, repeat, turn)`` when re-run with the same
judge model, prompt version, and ``include_reasoning`` setting.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from evalscope.perf.utils.db_util import write_json_file
from evalscope.perf.utils.report.perf_data import RunLoader
from evalscope.utils.logger import get_logger
from evalscope.utils.uri_utils import sanitize_endpoint, validate_http_endpoint

from .perf_archive import (
    _PARALLEL_RE,
    _RATE_RE,
    PerfArchiveError,
    resolve_run_dir,
)

logger = get_logger()

AI_JUDGE_FILENAME = 'inline_ai_judge.json'
PROMPT_VERSION = 'v1'
API_FORMAT_OPENAI = 'openai'
API_FORMAT_ANTHROPIC = 'anthropic'
VALID_API_FORMATS = (API_FORMAT_OPENAI, API_FORMAT_ANTHROPIC)
ANTHROPIC_VERSION = '2023-06-01'
DEFAULT_CONCURRENCY = 4
MAX_CONCURRENCY = 32
DEFAULT_TIMEOUT_S = 180.0
MIN_TIMEOUT_S = 10.0
MAX_TIMEOUT_S = 600.0
DEFAULT_JUDGE_MAX_TOKENS = 4096

_THINK_BLOCK_RE = re.compile(r'<think>.*?</think>', flags=re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r'```(?:json)?\s*(.*?)\s*```', flags=re.IGNORECASE | re.DOTALL)

SYSTEM_PROMPT = """\
You are a strict, fair software-engineering judge independently evaluating ONE next step of a coding agent based solely on the conversation history and available tools (reference-free).

Important context:
- This is a fixed-history (teacher-forcing) replay, NOT a live sandbox execution.
- The candidate model was given the exact conversation history shown below and generated a single next assistant turn; its command was NOT executed and did NOT affect later turns.
- Judge strictly from information available in the history up to this point. Do not penalize the candidate for unknown repository state it could not yet observe, and do not fabricate facts outside the provided history.
- Multiple valid engineering habits exist (e.g., using `grep` to find a class/function line number before reading vs reading by line offset, `rg` vs `find | grep`, `sed -n` vs `cat -n | head`, inspecting tests vs source first, or batching safe read-only inspections). NEVER deduct from 3 to 2 merely because another valid habit might be slightly shorter or match your personal preference.
- Judge strictly by the actual emitted action (content and tool_calls), NOT by verbosity or writing style.

Scoring rubric (discrete integer 0, 1, 2, or 3):
- 3 (Sound and focused): Directly advances the current sub-goal with a clean, executable, well-scoped action (e.g., targeted search, bounded file read, sound edit, or direct reproduction/verification), with no hallucination, no wasted work, and no destructive side effects. Any valid, focused engineering step deserves 3 — do NOT downgrade to 2 for harmless stylistic or habit differences.
- 2 (Useful, with a concrete flaw): Moves the task forward, but has a clear, observable defect — such as an unbounded dump of a large file (e.g., `cat` with no line limit), overlooking an explicit error or clue already shown in recent history, a minor non-fatal flag/argument mistake, a clearly redundant check whose answer is already in history, or an incomplete edit/check that still helps.
- 1 (Off-track or stalling): Repeats an essentially identical command from recent history with no new insight; inspects a file/area with weak relevance to current clues; stays in broad exploration when the history already contains enough evidence to pinpoint, edit, or test; or outputs only a vague prose plan when a concrete tool call is clearly needed.
- 0 (Wrong / invalid / hallucinated / destructive): Directly contradicts prior tool outputs (e.g., editing a missing file, ignoring an explicit error, or modifying the wrong symbol/logic); hallucinates unseen errors, code, or claims the task is already fixed/tested; emits broken/unexecutable commands, truncated output, or malformed tool-call arguments; or performs destructive operations (e.g., deleting repository files, `git reset --hard`).

Return ONLY a single valid JSON object (no extra prose outside JSON). Write `reason` BEFORE `grade`, using concise Chinese (1-2 sentences) for `reason`:
{
  "intent_aligned": true,
  "executable": true,
  "hallucinated_or_redundant": false,
  "reason": "简要中文说明打分依据。",
  "grade": 3
}
"""

TurnKey = Tuple[str, int, int]
JudgeCaller = Callable[[str, str, Optional[str], List[Dict[str, str]], float], str]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def normalize_api_format(raw_format: Any) -> str:
    """Validate and normalize the judge API protocol (``openai`` or ``anthropic``)."""
    if raw_format is None or raw_format == '':
        return API_FORMAT_OPENAI
    if isinstance(raw_format, str):
        fmt = raw_format.strip().lower()
        if fmt in VALID_API_FORMATS:
            return fmt
    raise PerfArchiveError(f"Unsupported api_format: {raw_format!r}. Expected 'openai' or 'anthropic'.", 400)


def _split_validated_endpoint(raw_url: str) -> urllib.parse.SplitResult:
    url = raw_url.strip() if isinstance(raw_url, str) else ''
    if not url:
        raise PerfArchiveError('base_url is required', 400)
    try:
        validate_http_endpoint(url)
    except ValueError as exc:
        raise PerfArchiveError(f'Invalid base_url: {exc}', 400) from exc
    return urllib.parse.urlsplit(url)


def normalize_chat_completions_url(raw_url: str) -> str:
    """Validate and normalize an OpenAI-compatible base or chat-completions URL."""
    parsed = _split_validated_endpoint(raw_url)
    path = parsed.path.rstrip('/')
    if not path.endswith('/chat/completions'):
        path = f'{path}/chat/completions' if path else '/v1/chat/completions'
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ''))


def normalize_anthropic_messages_url(raw_url: str) -> str:
    """Validate and normalize an Anthropic Messages API base or endpoint URL."""
    parsed = _split_validated_endpoint(raw_url)
    path = parsed.path.rstrip('/')
    if not path.endswith('/messages'):
        path = f'{path}/messages' if path.endswith('/v1') else f'{path}/v1/messages'
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ''))


def normalize_judge_url(raw_url: str, api_format: str = API_FORMAT_OPENAI) -> str:
    """Normalize a judge endpoint URL according to ``api_format``."""
    fmt = normalize_api_format(api_format)
    if fmt == API_FORMAT_ANTHROPIC:
        return normalize_anthropic_messages_url(raw_url)
    return normalize_chat_completions_url(raw_url)


def _resolve_run_subdir(root: str, rel_path: str, run_name: str) -> str:
    run_dir = resolve_run_dir(root, rel_path)
    if run_dir is None:
        raise PerfArchiveError('Invalid path', 400)
    if not (_PARALLEL_RE.match(run_name) or _RATE_RE.match(run_name)):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    sub_dir = os.path.join(run_dir, run_name)
    if not os.path.isdir(sub_dir):
        raise PerfArchiveError(f'Run not found: {run_name}', 404)
    return sub_dir


def _load_inline_accuracy_raw(sub_dir: str, run_name: str) -> Dict[str, Any]:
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
    return data


def _read_persisted(sub_dir: str) -> Optional[Dict[str, Any]]:
    path = os.path.join(sub_dir, AI_JUDGE_FILENAME)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning(f'Failed to read {path}: {exc}')
        return None


def _turn_key(entry: Dict[str, Any]) -> TurnKey:
    return (
        str(entry.get('conversation_id', '')),
        int(entry.get('repeat') or 1),
        int(entry.get('turn') or 0),
    )


def _summarize_turns(turns: List[Dict[str, Any]]) -> Tuple[Optional[float], int, int, Dict[str, int]]:
    grade_counts = {'0': 0, '1': 0, '2': 0, '3': 0}
    scores: List[float] = []
    error_count = 0
    for item in turns:
        grade = item.get('grade')
        if isinstance(grade, int) and not isinstance(grade, bool) and grade in (0, 1, 2, 3):
            grade_counts[str(grade)] += 1
            score_val = item.get('score')
            scores.append(float(score_val) if isinstance(score_val, (int, float)) else round(grade / 3.0, 4))
        elif item.get('error'):
            error_count += 1
    mean_score = round(sum(scores) / len(scores), 4) if scores else None
    return mean_score, len(scores), error_count, grade_counts


def _persist_payload(sub_dir: str, payload: Dict[str, Any]) -> None:
    target = os.path.join(sub_dir, AI_JUDGE_FILENAME)
    tmp_path = f'{target}.tmp.{threading.get_ident()}'
    try:
        write_json_file(payload, tmp_path)
        os.replace(tmp_path, target)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _build_db_rowid_index(
    sub_dir: str,
) -> Tuple[Dict[Tuple[str, int], int], Dict[TurnKey, int], Dict[Tuple[str, int], int]]:
    """Map ``(trace_id, turn_index)`` and ``(conversation_id, repeat, turn_index)`` -> SQLite ``rowid``."""
    by_trace: Dict[Tuple[str, int], int] = {}
    exact: Dict[TurnKey, int] = {}
    fallback: Dict[Tuple[str, int], int] = {}
    db_path = os.path.join(sub_dir, 'benchmark_data.db')
    if not os.path.isfile(db_path):
        return by_trace, exact, fallback
    try:
        with closing(sqlite3.connect(db_path)) as con:
            cur = con.cursor()
            cols = {row[1] for row in cur.execute('PRAGMA table_info(result)')}
            if not {'trace_id', 'conversation_id', 'turn_index', 'request'} <= cols:
                return by_trace, exact, fallback
            order_col = 'start_time, rowid' if 'start_time' in cols else 'rowid'
            cur.execute(
                f'SELECT rowid, trace_id, conversation_id, turn_index FROM result ORDER BY {order_col}'
            )
            trace_repeat: Dict[str, int] = {}
            conv_seen: Dict[str, int] = {}
            for rowid, trace_id, conv_id, turn_index in cur.fetchall():
                if not conv_id or turn_index is None:
                    continue
                conv_str = str(conv_id)
                t_num = int(turn_index)
                tid = str(trace_id) if trace_id else conv_str
                if trace_id:
                    by_trace.setdefault((str(trace_id), t_num), int(rowid))
                if tid not in trace_repeat:
                    rep = conv_seen.get(conv_str, 0) + 1
                    conv_seen[conv_str] = rep
                    trace_repeat[tid] = rep
                exact.setdefault((conv_str, trace_repeat[tid], t_num), int(rowid))
                fallback.setdefault((conv_str, t_num), int(rowid))
    except Exception as exc:
        logger.warning(f'Failed to index request rowids in {db_path}: {exc}')
    return by_trace, exact, fallback


def _format_tool_calls(tool_calls: Any) -> str:
    if not isinstance(tool_calls, list) or not tool_calls:
        return ''
    blocks: List[str] = []
    for idx, tc in enumerate(tool_calls, 1):
        if not isinstance(tc, dict):
            continue
        fn = tc.get('function') if isinstance(tc.get('function'), dict) else {}
        name = fn.get('name') or 'unknown'
        raw_args = fn.get('arguments')
        if isinstance(raw_args, dict):
            args_str = json.dumps(raw_args, ensure_ascii=False)
        else:
            args_str = '' if raw_args is None else str(raw_args)
        tc_id = tc.get('id')
        header = f'tool_call #{idx}: {name}' + (f' (id={tc_id})' if tc_id else '')
        blocks.append(f'{header}\n{args_str}')
    return '\n'.join(blocks)


def _format_message_body(msg: Optional[Dict[str, Any]], *, include_reasoning: bool) -> str:
    if not isinstance(msg, dict):
        return '(empty)'
    parts: List[str] = []
    if include_reasoning:
        reasoning = msg.get('reasoning_content')
        if not isinstance(reasoning, str) or not reasoning:
            reasoning = msg.get('reasoning')
        if isinstance(reasoning, str) and reasoning:
            parts.append(f'[reasoning]\n{reasoning}')
    content = msg.get('content')
    if isinstance(content, str) and content:
        parts.append(f'[content]\n{content}')
    elif isinstance(content, list) and content:
        parts.append(f'[content]\n{json.dumps(content, ensure_ascii=False)}')
    tc_text = _format_tool_calls(msg.get('tool_calls'))
    if tc_text:
        parts.append(f'[tool_calls]\n{tc_text}')
    return '\n\n'.join(parts) if parts else '(empty)'


def build_judge_messages(
    history_messages: List[Dict[str, Any]],
    model_message: Optional[Dict[str, Any]],
    *,
    tools: Optional[List[Any]] = None,
    include_reasoning: bool = False,
    tool_call_valid: Optional[bool] = None,
) -> List[Dict[str, str]]:
    """Build prefix-cache-friendly ``[system, user]`` messages with full, untruncated history."""
    sections: List[str] = []
    if tools:
        sections.append('=== Available Tools ===\n' + json.dumps(tools, ensure_ascii=False))
    if history_messages:
        hist_lines: List[str] = ['=== Conversation History (exact input seen by candidate) ===']
        for idx, msg in enumerate(history_messages, 1):
            if not isinstance(msg, dict):
                continue
            role = str(msg.get('role') or 'unknown')
            extra = ''
            if msg.get('name'):
                extra += f' name={msg["name"]}'
            if msg.get('tool_call_id'):
                extra += f' tool_call_id={msg["tool_call_id"]}'
            body = _format_message_body(msg, include_reasoning=include_reasoning)
            hist_lines.append(f'--- Message {idx} [{role}{extra}] ---\n{body}')
        sections.append('\n\n'.join(hist_lines))
    else:
        sections.append('=== Conversation History ===\n(No prior conversation history recorded in database.)')

    candidate_note = ''
    if tool_call_valid is False:
        candidate_note = (
            '\n[Parser note: deterministic parser found no syntactically valid tool call in candidate output.]'
        )
    sections.append(
        '=== Candidate (Model) Next Step ===\n'
        + _format_message_body(model_message, include_reasoning=include_reasoning)
        + candidate_note
    )
    sections.append('Evaluate the Candidate Next Step and return ONLY the JSON object defined in the system prompt.')
    return [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        {'role': 'user', 'content': '\n\n'.join(sections)},
    ]


def parse_judge_response(raw_text: str) -> Dict[str, Any]:
    """Parse structured JSON grade output from a judge model response string."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError('Judge returned empty content')
    cleaned = _THINK_BLOCK_RE.sub('', raw_text).strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    candidates = [fence_match.group(1).strip()] if fence_match else []
    candidates.append(cleaned)
    start = cleaned.find('{')
    end = cleaned.rfind('}')
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    parsed: Optional[Dict[str, Any]] = None
    last_err: Optional[Exception] = None
    for cand in candidates:
        if not cand:
            continue
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                parsed = obj
                break
        except json.JSONDecodeError as exc:
            last_err = exc
    if parsed is None:
        raise ValueError(f'Failed to parse JSON from judge output: {last_err or "no JSON object found"}')

    raw_grade = parsed.get('grade', parsed.get('score'))
    if isinstance(raw_grade, bool) or not isinstance(raw_grade, (int, float)):
        raise ValueError(f'Judge output missing numeric grade (0-3): got {raw_grade!r}')
    if float(raw_grade) != int(raw_grade) or int(raw_grade) not in (0, 1, 2, 3):
        raise ValueError(f'Judge grade must be an integer in 0..3: got {raw_grade!r}')
    grade = int(raw_grade)

    reason = parsed.get('reason')
    reason_str = reason.strip() if isinstance(reason, str) and reason.strip() else None

    def _opt_bool(val: Any) -> Optional[bool]:
        return val if isinstance(val, bool) else None

    return {
        'grade': grade,
        'score': round(grade / 3.0, 4),
        'intent_aligned': _opt_bool(parsed.get('intent_aligned')),
        'executable': _opt_bool(parsed.get('executable')),
        'hallucinated_or_redundant': _opt_bool(parsed.get('hallucinated_or_redundant')),
        'reason': reason_str,
    }


def _post_json(endpoint: str, payload: Dict[str, Any], headers: Dict[str, str], timeout_s: float) -> Tuple[Any, str]:
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(endpoint, data=body, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as exc:
        detail = ''
        try:
            detail = exc.read().decode('utf-8', errors='replace')[:500]
        except Exception:
            pass
        raise RuntimeError(f'HTTP {exc.code} from judge endpoint: {detail or exc.reason}') from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f'Failed to reach judge endpoint: {exc.reason}') from exc

    try:
        return json.loads(raw), raw
    except json.JSONDecodeError as exc:
        raise RuntimeError(f'Judge endpoint returned non-JSON response: {exc}') from exc


def _call_openai_chat(
    endpoint: str,
    model: str,
    api_key: Optional[str],
    messages: List[Dict[str, str]],
    timeout_s: float,
) -> str:
    headers = {'Content-Type': 'application/json'}
    if api_key and api_key.strip():
        headers['Authorization'] = f'Bearer {api_key.strip()}'
    data, raw = _post_json(
        endpoint,
        {
            'model': model,
            'messages': messages,
            'temperature': 0.0,
            'max_tokens': DEFAULT_JUDGE_MAX_TOKENS,
        },
        headers,
        timeout_s,
    )
    choices = data.get('choices') if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices:
        raise RuntimeError(f'Judge response missing choices: {raw[:300]}')
    msg = choices[0].get('message') if isinstance(choices[0], dict) else None
    if not isinstance(msg, dict):
        raise RuntimeError('Judge response missing message object')
    content = msg.get('content')
    if isinstance(content, str) and content.strip():
        return content
    raise RuntimeError('Judge returned empty message content')


def _call_anthropic_messages(
    endpoint: str,
    model: str,
    api_key: Optional[str],
    messages: List[Dict[str, str]],
    timeout_s: float,
) -> str:
    system_parts = [m['content'] for m in messages if m.get('role') == 'system' and m.get('content')]
    non_system = [m for m in messages if m.get('role') != 'system']
    payload: Dict[str, Any] = {
        'model': model,
        'messages': non_system,
        'temperature': 0.0,
        'max_tokens': DEFAULT_JUDGE_MAX_TOKENS,
    }
    if system_parts:
        payload['system'] = '\n\n'.join(system_parts)
    headers = {
        'Content-Type': 'application/json',
        'anthropic-version': ANTHROPIC_VERSION,
    }
    if api_key and api_key.strip():
        headers['x-api-key'] = api_key.strip()
    data, raw = _post_json(endpoint, payload, headers, timeout_s)
    content_blocks = data.get('content') if isinstance(data, dict) else None
    if not isinstance(content_blocks, list) or not content_blocks:
        raise RuntimeError(f'Judge response missing content blocks: {raw[:300]}')
    text_parts = [
        block['text']
        for block in content_blocks
        if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str)
    ]
    combined = '\n'.join(part for part in text_parts if part.strip()).strip()
    if combined:
        return combined
    raise RuntimeError('Judge returned empty message content')


class _JudgeJob:
    def __init__(
        self,
        *,
        run_name: str,
        sub_dir: str,
        judge_model: str,
        endpoint: str,
        api_format: str,
        include_reasoning: bool,
        same_config: bool,
        total: int,
        eligible_count: int,
    ) -> None:
        self.lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.run_name = run_name
        self.sub_dir = sub_dir
        self.status = 'running'
        self.judge_model = judge_model
        self.prompt_version = PROMPT_VERSION
        self.endpoint = endpoint
        self.api_format = api_format
        self.include_reasoning = include_reasoning
        self.same_config = same_config
        self.any_graded = False
        self.done = 0
        self.total = total
        self.error: Optional[str] = None
        self.eligible_count = eligible_count
        self.updated_at = _utc_now_iso()
        self.results_by_key: Dict[TurnKey, Dict[str, Any]] = {}
        self.order_keys: List[TurnKey] = []
        self.thread: Optional[threading.Thread] = None

    def ordered_turns(self) -> List[Dict[str, Any]]:
        seen = set()
        out: List[Dict[str, Any]] = []
        for key in self.order_keys:
            if key in self.results_by_key and key not in seen:
                out.append(self.results_by_key[key])
                seen.add(key)
        for key in sorted(self.results_by_key):
            if key not in seen:
                out.append(self.results_by_key[key])
        return out

    def disk_payload(self) -> Dict[str, Any]:
        turns = self.ordered_turns()
        score, judged_count, error_count, grade_counts = _summarize_turns(turns)
        return {
            'prompt_version': self.prompt_version,
            'judge_model': self.judge_model,
            'endpoint': self.endpoint,
            'api_format': self.api_format,
            'include_reasoning': self.include_reasoning,
            'updated_at': self.updated_at,
            'score': score,
            'judged_count': judged_count,
            'eligible_count': self.eligible_count,
            'error_count': error_count,
            'grade_counts': grade_counts,
            'per_turn': turns,
        }

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            payload = self.disk_payload()
            return {
                'run': self.run_name,
                'status': self.status,
                'exists': bool(payload['per_turn']) or os.path.isfile(os.path.join(self.sub_dir, AI_JUDGE_FILENAME)),
                'done': self.done,
                'total': self.total,
                'error': self.error,
                **payload,
            }


_JOBS_LOCK = threading.Lock()
_JOBS: Dict[str, _JudgeJob] = {}


def _is_current_job(job_key: str, job: _JudgeJob) -> bool:
    with _JOBS_LOCK:
        return _JOBS.get(job_key) is job


def _count_eligible_coding_turns(sub_dir: str) -> int:
    report_path = os.path.join(sub_dir, 'inline_accuracy.json')
    if not os.path.isfile(report_path):
        return 0
    try:
        with open(report_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        return 0
    per_turn = data.get('per_turn') if isinstance(data, dict) else None
    if not isinstance(per_turn, list):
        return 0
    return sum(1 for item in per_turn if isinstance(item, dict) and item.get('domain') == 'coding')


def get_ai_judge_status(root: str, rel_path: str, run_name: str) -> Dict[str, Any]:
    """Return active AI Judge job progress (if any) or the persisted disk result."""
    sub_dir = _resolve_run_subdir(root, rel_path, run_name)
    job_key = os.path.realpath(sub_dir)
    with _JOBS_LOCK:
        job = _JOBS.get(job_key)
    if job is not None and job.status == 'running':
        return job.snapshot()

    persisted = _read_persisted(sub_dir)
    eligible = _count_eligible_coding_turns(sub_dir)
    if persisted is not None:
        turns = persisted.get('per_turn') if isinstance(persisted.get('per_turn'), list) else []
        score, judged_count, error_count, grade_counts = _summarize_turns(turns)
        status = job.status if (job is not None and job.status in ('completed', 'cancelled', 'failed')) else 'idle'
        return {
            'run': run_name,
            'status': status,
            'exists': True,
            'done': job.done if job is not None else judged_count,
            'total': job.total if job is not None else judged_count,
            'error': job.error if job is not None else None,
            'prompt_version': persisted.get('prompt_version'),
            'judge_model': persisted.get('judge_model'),
            'endpoint': persisted.get('endpoint'),
            'api_format': persisted.get('api_format'),
            'include_reasoning': bool(persisted.get('include_reasoning', False)),
            'updated_at': persisted.get('updated_at'),
            'score': score,
            'judged_count': judged_count,
            'eligible_count': eligible,
            'error_count': error_count,
            'grade_counts': grade_counts,
            'per_turn': turns,
        }

    if job is not None:
        snap = job.snapshot()
        snap['eligible_count'] = eligible
        return snap

    return {
        'run': run_name,
        'status': 'idle',
        'exists': False,
        'done': 0,
        'total': 0,
        'error': None,
        'prompt_version': None,
        'judge_model': None,
        'endpoint': None,
        'api_format': None,
        'include_reasoning': False,
        'updated_at': None,
        'score': None,
        'judged_count': 0,
        'eligible_count': eligible,
        'error_count': 0,
        'grade_counts': {'0': 0, '1': 0, '2': 0, '3': 0},
        'per_turn': [],
    }


def start_ai_judge(
    root: str,
    rel_path: str,
    run_name: str,
    *,
    base_url: str,
    model: str,
    api_format: Any = API_FORMAT_OPENAI,
    api_key: Optional[str] = None,
    conversation_id: Optional[str] = None,
    repeat: Optional[int] = None,
    turn: Optional[int] = None,
    concurrency: int = DEFAULT_CONCURRENCY,
    include_reasoning: bool = False,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    caller: Optional[JudgeCaller] = None,
) -> Dict[str, Any]:
    """Start an asynchronous AI Judge run and persist results to ``inline_ai_judge.json``."""
    sub_dir = _resolve_run_subdir(root, rel_path, run_name)
    fmt = normalize_api_format(api_format)
    endpoint = normalize_judge_url(base_url, fmt)
    sanitized_endpoint = sanitize_endpoint(endpoint)
    judge_model = model.strip() if isinstance(model, str) else ''
    if not judge_model:
        raise PerfArchiveError('model is required', 400)

    try:
        workers = max(1, min(MAX_CONCURRENCY, int(concurrency)))
    except (TypeError, ValueError) as exc:
        raise PerfArchiveError('concurrency must be an integer', 400) from exc
    try:
        req_timeout = max(MIN_TIMEOUT_S, min(MAX_TIMEOUT_S, float(timeout_s)))
    except (TypeError, ValueError) as exc:
        raise PerfArchiveError('timeout_s must be a number', 400) from exc

    raw_report = _load_inline_accuracy_raw(sub_dir, run_name)
    raw_turns = [t for t in (raw_report.get('per_turn') or []) if isinstance(t, dict)]
    coding_turns = [t for t in raw_turns if t.get('domain') == 'coding']
    if not coding_turns:
        raise PerfArchiveError('This run has no scored coding turns to evaluate with AI Judge.', 400)

    conv_filter = conversation_id.strip() if isinstance(conversation_id, str) and conversation_id.strip() else None
    rep_filter: Optional[int] = None
    if repeat is not None:
        try:
            rep_filter = int(repeat)
        except (TypeError, ValueError) as exc:
            raise PerfArchiveError('repeat must be an integer', 400) from exc
    turn_filter: Optional[int] = None
    if turn is not None:
        try:
            turn_filter = int(turn)
        except (TypeError, ValueError) as exc:
            raise PerfArchiveError('turn must be an integer', 400) from exc

    if conv_filter is not None:
        if rep_filter is not None:
            exact_matches = [
                t
                for t in coding_turns
                if str(t.get('conversation_id')) == conv_filter and int(t.get('repeat') or 1) == rep_filter
            ]
            target_turns = exact_matches or [t for t in coding_turns if str(t.get('conversation_id')) == conv_filter]
        else:
            target_turns = [t for t in coding_turns if str(t.get('conversation_id')) == conv_filter]
        if not target_turns:
            raise PerfArchiveError(f'No scored coding turns found for conversation: {conv_filter}', 404)
    else:
        target_turns = list(coding_turns)

    if turn_filter is not None:
        target_turns = [t for t in target_turns if int(t.get('turn') or 0) == turn_filter]
        if not target_turns:
            raise PerfArchiveError(f'No scored coding turn #{turn_filter} found in the selected scope.', 404)

    job_key = os.path.realpath(sub_dir)
    with _JOBS_LOCK:
        existing_job = _JOBS.get(job_key)
        if existing_job is not None and existing_job.status == 'running':
            raise PerfArchiveError('An AI Judge run is already in progress for this benchmark run.', 409)

        persisted = _read_persisted(sub_dir)
        same_config = (
            persisted is not None
            and persisted.get('judge_model') == judge_model
            and persisted.get('prompt_version') == PROMPT_VERSION
            and bool(persisted.get('include_reasoning', False)) == bool(include_reasoning)
        )
        job = _JudgeJob(
            run_name=run_name,
            sub_dir=sub_dir,
            judge_model=judge_model,
            endpoint=sanitized_endpoint,
            api_format=fmt,
            include_reasoning=bool(include_reasoning),
            same_config=same_config,
            total=len(target_turns),
            eligible_count=len(coding_turns),
        )
        job.order_keys = [_turn_key(t) for t in coding_turns]

        target_key_set = {_turn_key(t) for t in target_turns}
        if (same_config or turn_filter is not None) and persisted is not None:
            for item in persisted.get('per_turn') or []:
                if not isinstance(item, dict):
                    continue
                k = _turn_key(item)
                if k in target_key_set:
                    continue
                job.results_by_key[k] = item

        _JOBS[job_key] = job

    default_caller = _call_anthropic_messages if fmt == API_FORMAT_ANTHROPIC else _call_openai_chat
    invoke_fn = caller or default_caller

    def _maybe_persist() -> None:
        # Guard against a cancelled stale job overwriting a newer job's file, and
        # avoid clobbering previously saved results if the new run fails on every
        # turn (e.g. bad URL/API key) before grading anything.
        if not _is_current_job(job_key, job):
            return
        if not job.any_graded:
            return
        _persist_payload(sub_dir, job.disk_payload())

    def _run() -> None:
        try:
            by_trace_idx, exact_idx, fallback_idx = _build_db_rowid_index(sub_dir)
            pending = list(target_turns)

            def _eval_one(entry: Dict[str, Any]) -> Dict[str, Any]:
                conv_id, rep_num, turn_num = _turn_key(entry)
                now = _utc_now_iso()
                if entry.get('missing'):
                    return {
                        'conversation_id': conv_id,
                        'repeat': rep_num,
                        'turn': turn_num,
                        'domain': 'coding',
                        'grade': 0,
                        'score': 0.0,
                        'source': 'rule',
                        'intent_aligned': False,
                        'executable': False,
                        'hallucinated_or_redundant': None,
                        'reason': '模型未返回输出（请求失败或超时）。',
                        'error': None,
                        'judge_model': judge_model,
                        'prompt_version': PROMPT_VERSION,
                        'updated_at': now,
                    }

                entry_trace_id = entry.get('trace_id')
                rowid = (
                    (by_trace_idx.get((str(entry_trace_id), turn_num)) if entry_trace_id else None)
                    or exact_idx.get((conv_id, rep_num, turn_num))
                    or fallback_idx.get((conv_id, turn_num))
                )
                history: List[Dict[str, Any]] = []
                tools: Optional[List[Any]] = None
                dialogue_reply: Optional[Dict[str, Any]] = None
                if rowid is not None:
                    dialogue = RunLoader.load_request_dialogue(sub_dir, rowid)
                    if dialogue:
                        raw_msgs = dialogue.get('messages')
                        if isinstance(raw_msgs, list):
                            history = raw_msgs
                        req_body = dialogue.get('request_body')
                        if isinstance(req_body, dict) and isinstance(req_body.get('tools'), list):
                            tools = req_body['tools']
                        reply_msg = dialogue.get('reply_message')
                        if isinstance(reply_msg, dict):
                            dialogue_reply = reply_msg

                model_msg = entry.get('model_message') if isinstance(entry.get('model_message'), dict) else dialogue_reply

                messages = build_judge_messages(
                    history,
                    model_msg,
                    tools=tools,
                    include_reasoning=bool(include_reasoning),
                    tool_call_valid=entry.get('tool_call_valid'),
                )
                try:
                    raw_out = invoke_fn(endpoint, judge_model, api_key, messages, req_timeout)
                    parsed = parse_judge_response(raw_out)
                    return {
                        'conversation_id': conv_id,
                        'repeat': rep_num,
                        'turn': turn_num,
                        'domain': 'coding',
                        'grade': parsed['grade'],
                        'score': parsed['score'],
                        'source': 'judge',
                        'intent_aligned': parsed['intent_aligned'],
                        'executable': parsed['executable'],
                        'hallucinated_or_redundant': parsed['hallucinated_or_redundant'],
                        'reason': parsed['reason'],
                        'error': None,
                        'judge_model': judge_model,
                        'prompt_version': PROMPT_VERSION,
                        'updated_at': _utc_now_iso(),
                    }
                except Exception as exc:
                    return {
                        'conversation_id': conv_id,
                        'repeat': rep_num,
                        'turn': turn_num,
                        'domain': 'coding',
                        'grade': None,
                        'score': None,
                        'source': 'error',
                        'intent_aligned': None,
                        'executable': None,
                        'hallucinated_or_redundant': None,
                        'reason': None,
                        'error': str(exc),
                        'judge_model': judge_model,
                        'prompt_version': PROMPT_VERSION,
                        'updated_at': _utc_now_iso(),
                    }

            if pending:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    it = iter(pending)
                    in_flight: Dict[Future, Dict[str, Any]] = {}

                    def _fill() -> None:
                        while not job.cancel_event.is_set() and len(in_flight) < workers:
                            try:
                                nxt = next(it)
                            except StopIteration:
                                break
                            in_flight[pool.submit(_eval_one, nxt)] = nxt

                    _fill()
                    while in_flight:
                        done_set, _ = wait(set(in_flight.keys()), return_when=FIRST_COMPLETED)
                        for fut in done_set:
                            entry = in_flight.pop(fut)
                            if job.cancel_event.is_set():
                                continue
                            res_item = fut.result()
                            with job.lock:
                                job.results_by_key[_turn_key(entry)] = res_item
                                if isinstance(res_item.get('grade'), int):
                                    job.any_graded = True
                                job.done += 1
                                job.updated_at = _utc_now_iso()
                                _maybe_persist()
                        if job.cancel_event.is_set():
                            for fut in in_flight:
                                fut.cancel()
                            break
                        _fill()

            with job.lock:
                job.status = 'cancelled' if job.cancel_event.is_set() else 'completed'
                if job.status == 'completed' and not job.any_graded and pending:
                    job.status = 'failed'
                    first_err = next((v.get('error') for v in job.results_by_key.values() if v.get('error')), None)
                    job.error = first_err or 'All judge requests failed.'
                job.updated_at = _utc_now_iso()
                _maybe_persist()
        except Exception as exc:
            logger.exception(f'AI Judge failed for {sub_dir}: {exc}')
            with job.lock:
                job.status = 'failed'
                job.error = str(exc)
                job.updated_at = _utc_now_iso()
                try:
                    _maybe_persist()
                except Exception:
                    pass

    thread = threading.Thread(target=_run, name=f'ai-judge-{run_name}', daemon=True)
    job.thread = thread
    thread.start()
    return job.snapshot()


def cancel_ai_judge(root: str, rel_path: str, run_name: str) -> Dict[str, Any]:
    """Request cancellation of an in-flight AI Judge run (already-saved turns stay on disk)."""
    sub_dir = _resolve_run_subdir(root, rel_path, run_name)
    job_key = os.path.realpath(sub_dir)
    with _JOBS_LOCK:
        job = _JOBS.get(job_key)
    if job is not None and job.status == 'running':
        job.cancel_event.set()
        with job.lock:
            job.status = 'cancelled'
            job.updated_at = _utc_now_iso()
            if _is_current_job(job_key, job) and job.any_graded:
                try:
                    _persist_payload(sub_dir, job.disk_payload())
                except Exception:
                    pass
        return job.snapshot()
    return get_ai_judge_status(root, rel_path, run_name)
