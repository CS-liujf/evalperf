# Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES (MLCommons endpoints).
# Adapted for EvalScope under the Apache License, Version 2.0.
# Source reference: https://github.com/mlcommons/endpoints
#   (src/inference_endpoint/evaluation/scoring.py, AgenticInferenceInlineScorer)
"""Inline accuracy scorer for fixed-history agentic replay benchmarks.

Scores completed assistant responses recorded during a performance replay against
the reference assistant turns embedded in the trajectory dataset — without
issuing a separate evaluation pass.

Scoring rules follow MLPerf Agentic Inference inline scoring:
- Conversations whose ``conversation_id`` matches ``^sim_\\d+$`` are treated as
  ``workflow`` domain; all other conversations are treated as ``coding`` domain.
- Only turns whose reference assistant turn carries scorable ground truth are
  included in the score denominator (others are recorded under
  ``excluded_turns``):
  - ``workflow``: reference has non-empty ``intent_codes``; model output scores
    ``1.0`` when its extracted intent code (``intent: Ixxx`` or last bare
    ``Ixxx`` in ``reasoning_content`` / ``content``) is in the ground-truth set,
    else ``0.0``.
  - ``coding``: reference has at least one recognized executable in ``bash``
    tool calls; scored as multiset IoU over normalized executable names.
- Issued scorable turns that failed or produced no assistant output stay in the
  denominator with score ``0.0`` and ``missing: true``.
"""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

from tabulate import tabulate

_EXECUTABLE_ALIASES: Dict[str, str] = {
    'python': 'python',
    'python2': 'python',
    'python3': 'python',
    'py': 'python',
    'pip': 'pip',
    'pip3': 'pip',
    'pytest': 'pytest',
    'pylint': 'pylint',
    'sphinx-build': 'sphinx',
    'sphinx-quickstart': 'sphinx',
    'cython': 'cython',
    'make': 'make',
    'conda': 'conda',
    'cat': 'cat',
    'head': 'head',
    'tail': 'tail',
    'less': 'cat',
    'more': 'cat',
    'wc': 'wc',
    'diff': 'diff',
    'grep': 'grep',
    'egrep': 'grep',
    'fgrep': 'grep',
    'rg': 'grep',
    'ag': 'grep',
    'sed': 'sed',
    'awk': 'awk',
    'gawk': 'awk',
    'tr': 'tr',
    'sort': 'sort',
    'uniq': 'uniq',
    'cut': 'cut',
    'find': 'find',
    'ls': 'ls',
    'locate': 'find',
    'xargs': 'xargs',
    'cp': 'cp',
    'mv': 'mv',
    'rm': 'rm',
    'mkdir': 'mkdir',
    'touch': 'touch',
    'tee': 'tee',
    'source': 'source',
    '.': 'source',
    'which': 'which',
    'alias': 'alias',
    'unset': 'unset',
    'export': 'export',
    'git': 'git',
    'curl': 'curl',
    'wget': 'curl',
    'true': 'true',
    'false': 'false',
    'timeout': 'timeout',
    'date': 'date',
    'apt-get': 'apt',
    'apt': 'apt',
    'yum': 'yum',
}

_SHELL_WRAPPERS: Set[str] = {'env', 'time', 'nice', 'sudo', 'exec', 'command'}
_WORKFLOW_CONVERSATION_RE = re.compile(r'^sim_\d+$')
_INTENT_RE = re.compile(r'\bintent:\s*(I\d{3})\b', re.IGNORECASE)
_BARE_INTENT_RE = re.compile(r'\bI(\d{3})\b')
_COMMAND_SEPARATOR_RE = re.compile(r'\|\||\||&&|;|\n')
_QUOTED_RE = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`")
_ENV_ASSIGNMENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')
_PY_VERSION_SUFFIX_RE = re.compile(r'\.\d+(\.\d+)?$')


def reconstruct_assistant_message(
    response_messages: Optional[List[Dict[str, Any]]],
    is_stream: bool,
) -> Optional[Dict[str, Any]]:
    """Reconstruct a normalized OpenAI assistant message from raw response payloads.

    Supports both non-streaming JSON responses (``choices[0].message``) and
    streaming SSE chunks (``choices[0].delta`` with incremental ``tool_calls``).
    Returns ``None`` if no choices payload was received.
    """
    if not response_messages:
        return None

    if not is_stream:
        for payload in response_messages:
            if not isinstance(payload, dict):
                continue
            choices = payload.get('choices')
            if not isinstance(choices, list) or not choices:
                continue
            first = choices[0]
            if not isinstance(first, dict):
                continue
            msg = first.get('message')
            if not isinstance(msg, dict):
                continue
            reasoning = msg.get('reasoning_content')
            if not isinstance(reasoning, str) or not reasoning:
                reasoning = msg.get('reasoning')
            tool_calls = msg.get('tool_calls')
            return {
                'role': 'assistant',
                'content': msg.get('content') if isinstance(msg.get('content'), str) else '',
                'reasoning_content': reasoning if isinstance(reasoning, str) else '',
                'tool_calls': list(tool_calls) if isinstance(tool_calls, list) and tool_calls else None,
            }
        return None

    content_parts: List[str] = []
    reasoning_parts: List[str] = []
    tool_calls_by_index: Dict[int, Dict[str, Any]] = {}
    saw_choice = False

    for chunk in response_messages:
        if not isinstance(chunk, dict):
            continue
        choices = chunk.get('choices')
        if not isinstance(choices, list) or not choices:
            continue
        first = choices[0]
        if not isinstance(first, dict):
            continue
        delta = first.get('delta')
        if not isinstance(delta, dict):
            continue
        saw_choice = True

        content = delta.get('content')
        if isinstance(content, str) and content:
            content_parts.append(content)

        reasoning = delta.get('reasoning_content')
        if not isinstance(reasoning, str) or not reasoning:
            reasoning = delta.get('reasoning')
        if isinstance(reasoning, str) and reasoning:
            reasoning_parts.append(reasoning)

        delta_calls = delta.get('tool_calls')
        if isinstance(delta_calls, list):
            for tc in delta_calls:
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

    if not saw_choice:
        return None

    ordered_calls = [tool_calls_by_index[idx] for idx in sorted(tool_calls_by_index)]
    return {
        'role': 'assistant',
        'content': ''.join(content_parts),
        'reasoning_content': ''.join(reasoning_parts),
        'tool_calls': ordered_calls or None,
    }


def _domain_for(conversation_id: str) -> str:
    return 'workflow' if _WORKFLOW_CONVERSATION_RE.match(conversation_id) else 'coding'


def _ground_truth_intents(turn: Dict[str, Any]) -> Set[str]:
    codes = turn.get('intent_codes')
    if not isinstance(codes, (list, tuple)):
        return set()
    return {code.upper() for code in codes if isinstance(code, str) and code}


def _model_intent(turn: Dict[str, Any]) -> Optional[str]:
    for field in ('reasoning_content', 'content'):
        text = turn.get(field) or ''
        if not isinstance(text, str):
            continue
        match = _INTENT_RE.search(text)
        if match is not None:
            return match.group(1).upper()
    for field in ('reasoning_content', 'content'):
        text = turn.get(field) or ''
        if not isinstance(text, str):
            continue
        matches = list(_BARE_INTENT_RE.finditer(text))
        if matches:
            return f'I{matches[-1].group(1)}'
    return None


_EDITOR_INSPECT_SUBCMDS = frozenset({'view'})
_EDITOR_EDIT_SUBCMDS = frozenset({'create', 'str_replace', 'insert', 'undo_edit'})


def _bash_actions(turn: Dict[str, Any]) -> List[str]:
    tool_calls = turn.get('tool_calls')
    if not isinstance(tool_calls, (list, tuple)):
        return []

    actions: List[str] = []
    for tool_call in tool_calls:
        if not isinstance(tool_call, dict):
            continue
        fn = tool_call.get('function') or {}
        if not isinstance(fn, dict):
            continue
        raw_name = fn.get('name')
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        tool_name = raw_name.strip().lower()
        args = fn.get('arguments')
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                continue
        if not isinstance(args, dict):
            continue

        if tool_name == 'str_replace_editor':
            subcmd = str(args.get('command') or '').strip().lower()
            actions.append(f'editor:{subcmd}' if subcmd else 'editor')
            continue
        if tool_name == 'submit':
            actions.append('submit')
            continue
        if tool_name != 'bash':
            continue

        command = args.get('command') or args.get('cmd')
        if not isinstance(command, str):
            continue

        command = _QUOTED_RE.sub(' ', command)
        for stage in _COMMAND_SEPARATOR_RE.split(command):
            tokens = stage.split()
            while tokens and (_ENV_ASSIGNMENT_RE.match(tokens[0]) or tokens[0] in _SHELL_WRAPPERS):
                tokens = tokens[1:]
            if not tokens:
                continue
            executable = tokens[0].rsplit('/', 1)[-1].lower()
            executable = _PY_VERSION_SUFFIX_RE.sub('', executable)
            action = _EXECUTABLE_ALIASES.get(executable)
            if action:
                actions.append(action)
    return actions


# ---------------------------------------------------------------------------
# Scheme A semantic action, target path, tool validity, and OSL helpers
# ---------------------------------------------------------------------------

_HEREDOC_RE = re.compile(
    r"<<-?\s*['\"]?([A-Za-z_]\w*)['\"]?[^\n]*\n.*?\n\1(?=[ \t]*(?:\n|$))",
    flags=re.S,
)
_QUOTED_MULTILINE_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"", flags=re.S)
_SED_SUBST_RE = re.compile(r"\bs/[^\s'\"]*")
_REPO_PATH_RE = re.compile(
    r'(?:(?:\.{0,2}/)?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.*-]*'
    r'|[A-Za-z0-9_.-]+\.(?:py|js|ts|tsx|jsx|vue|go|rs|c|cc|cpp|h|hpp|java|json|ya?ml|toml|md|txt|sh|cfg|ini|html|css|sql))'
)

_PIPE_FILTER_CMDS = frozenset({'head', 'tail', 'sort', 'uniq', 'wc', 'cut', 'tr', 'less', 'more', 'nl', 'tee', 'xargs'})
_SEM_INSPECT_CMDS = frozenset(
    {
        'cat',
        'grep',
        'egrep',
        'fgrep',
        'rg',
        'ag',
        'ack',
        'find',
        'ls',
        'll',
        'la',
        'dir',
        'tree',
        'head',
        'tail',
        'nl',
        'less',
        'more',
        'awk',
        'stat',
        'file',
        'wc',
        'diff',
        'cmp',
    }
)
_SEM_EDIT_CMDS = frozenset({'patch', 'apply_patch', 'cp', 'mv', 'rm', 'mkdir', 'touch', 'chmod', 'ln'})
_SEM_EXEC_CMDS = frozenset(
    {
        'pytest',
        'python',
        'node',
        'deno',
        'bun',
        'go',
        'cargo',
        'rustc',
        'gcc',
        'g++',
        'clang',
        'make',
        'cmake',
        'bash',
        'sh',
        'zsh',
        'java',
        'javac',
        'mvn',
        'gradle',
        'ruby',
        'perl',
    }
)
_SEM_ENV_CMDS = frozenset(
    {'pip', 'pip3', 'uv', 'conda', 'poetry', 'pipenv', 'npm', 'yarn', 'pnpm', 'apt', 'apt-get', 'brew'}
)
_SEM_IGNORE_CMDS = frozenset({'cd', 'pwd', 'export', 'unset', 'true', 'false', 'source', '.', 'echo', 'printf'})
_GIT_READ_SUBCMDS = frozenset({'diff', 'log', 'status', 'show', 'branch', 'grep', 'blame', 'rev-parse'})


def _normalize_target_path(raw: str) -> Optional[str]:
    path = raw.strip('\'"(),;:')
    path = re.sub(r'^/testbed/', '', path)
    path = re.sub(r'^\./', '', path)
    path = path.rstrip('/')
    if (
        not path
        or len(path) < 2
        or '*' in path
        or path.startswith('/dev/')
        or path.startswith('/tmp/')
        or path in ('.', '..', '/testbed')
    ):
        return None
    return path


def _extract_paths(text: str) -> Set[str]:
    cleaned = _SED_SUBST_RE.sub(' ', text)
    targets: Set[str] = set()
    for match in _REPO_PATH_RE.findall(cleaned):
        normalized = _normalize_target_path(match)
        if normalized:
            targets.add(normalized)
    return targets


def _extract_coding_semantic(message: Dict[str, Any]) -> Tuple[bool, List[str], List[str]]:
    """Extract Scheme A tool-call validity, semantic action families, and repo target paths."""
    families: Set[str] = set()
    targets: Set[str] = set()
    tool_calls = message.get('tool_calls') or []
    if not isinstance(tool_calls, list):
        return False, [], []

    valid_tc = False
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        fn = tc.get('function')
        if not isinstance(fn, dict):
            continue
        name = fn.get('name')
        if not isinstance(name, str) or not name.strip():
            continue
        raw_args = fn.get('arguments')
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                continue
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            continue
        if not isinstance(args, dict):
            continue

        tool_name = name.strip().lower()
        if tool_name == 'str_replace_editor':
            valid_tc = True
            subcmd = str(args.get('command') or '').strip().lower()
            if subcmd in _EDITOR_INSPECT_SUBCMDS:
                families.add('inspect')
            elif subcmd in _EDITOR_EDIT_SUBCMDS:
                families.add('edit')
            else:
                families.add('tool:str_replace_editor')
            raw_path = args.get('path')
            if isinstance(raw_path, str):
                norm_path = _normalize_target_path(raw_path)
                if norm_path:
                    targets.add(norm_path)
            continue
        if tool_name == 'submit':
            valid_tc = True
            families.add('submit')
            continue
        if tool_name != 'bash':
            valid_tc = True
            families.add(f'tool:{tool_name}')
            for value in args.values():
                if isinstance(value, str):
                    targets.update(_extract_paths(value))
            continue

        command = args.get('command') or args.get('cmd')
        if not isinstance(command, str) or not command.strip():
            continue
        valid_tc = True
        targets.update(_extract_paths(command))

        cmd_clean = _HEREDOC_RE.sub(' ', command)
        cmd_clean = _QUOTED_MULTILINE_RE.sub(' ', cmd_clean)
        for seg in re.split(r'\s*(?:&&|\|\||;|\n)\s*', cmd_clean):
            seg = seg.strip()
            if not seg:
                continue
            pipe_parts = [p.strip() for p in re.split(r'(?<!\|)\|(?!\|)', seg) if p.strip()]
            seg_families: List[str] = []
            for p_idx, part in enumerate(pipe_parts):
                tokens = part.split()
                while tokens and (_ENV_ASSIGNMENT_RE.match(tokens[0]) or tokens[0] in _SHELL_WRAPPERS):
                    tokens = tokens[1:]
                if not tokens:
                    continue
                exe = tokens[0].rsplit('/', 1)[-1].lower()
                exe = _PY_VERSION_SUFFIX_RE.sub('', exe)
                if exe in _SEM_IGNORE_CMDS:
                    continue
                if p_idx > 0 and exe in _PIPE_FILTER_CMDS and seg_families:
                    if exe == 'xargs' and len(tokens) > 1:
                        exe = _PY_VERSION_SUFFIX_RE.sub('', tokens[1].rsplit('/', 1)[-1].lower())
                    else:
                        continue
                exe = _EXECUTABLE_ALIASES.get(exe, exe)

                if exe == 'git':
                    sub = tokens[1].lower() if len(tokens) > 1 else ''
                    fam = 'vcs_read' if sub in _GIT_READ_SUBCMDS else 'vcs_write'
                elif exe == 'sed':
                    fam = 'edit' if any(t == '-i' or t.startswith('-i') for t in tokens[1:]) else 'inspect'
                elif exe == 'cat':
                    fam = 'edit' if ('>' in part) else 'inspect'
                elif exe == 'python':
                    if 'open(' in command and ("'w'" in command or '"w"' in command or 'write_text' in command):
                        fam = 'edit'
                    else:
                        fam = 'exec'
                elif exe in _SEM_INSPECT_CMDS:
                    fam = 'inspect'
                elif exe in _SEM_EDIT_CMDS:
                    fam = 'edit'
                elif exe in _SEM_EXEC_CMDS:
                    fam = 'exec'
                elif exe in _SEM_ENV_CMDS:
                    fam = 'env'
                else:
                    continue
                seg_families.append(fam)
            families.update(seg_families)

        if not families and valid_tc:
            families.add('other')

    return valid_tc, sorted(families), sorted(targets)


def _has_valid_tool_call(message: Dict[str, Any]) -> bool:
    """Return True if *message* contains at least one syntactically valid tool call."""
    tool_calls = message.get('tool_calls') or []
    if not isinstance(tool_calls, list):
        return False
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        fn = tc.get('function')
        if not isinstance(fn, dict):
            continue
        name = fn.get('name')
        if not isinstance(name, str) or not name.strip():
            continue
        raw_args = fn.get('arguments')
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                continue
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            continue
        if isinstance(args, dict):
            return True
    return False


def _compact_assistant_snapshot(message: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return a clean, JSON-serializable snapshot of an assistant turn for report inspection."""
    if not isinstance(message, dict):
        return None
    snapshot: Dict[str, Any] = {}
    content = message.get('content')
    if isinstance(content, str) and content:
        snapshot['content'] = content
    reasoning = message.get('reasoning_content') or message.get('reasoning')
    if isinstance(reasoning, str) and reasoning:
        snapshot['reasoning_content'] = reasoning
    tool_calls = message.get('tool_calls')
    if isinstance(tool_calls, list) and tool_calls:
        snapshot['tool_calls'] = tool_calls
    intent_codes = message.get('intent_codes')
    if isinstance(intent_codes, list) and intent_codes:
        snapshot['intent_codes'] = [str(code) for code in intent_codes]
    return snapshot or None


def _extract_reasoning_text(message: Dict[str, Any]) -> str:
    """Return reasoning text from ``reasoning_content`` with ``reasoning`` fallback."""
    for key in ('reasoning_content', 'reasoning'):
        val = message.get(key)
        if isinstance(val, str) and val:
            return val
    return ''


def _assistant_payload_text(message: Dict[str, Any]) -> str:
    """Concatenate assistant output text (reasoning + content + tool_call payloads) for length checks."""
    parts: List[str] = []
    reasoning = _extract_reasoning_text(message)
    if reasoning:
        parts.append(reasoning)
    content = message.get('content')
    if isinstance(content, str) and content:
        parts.append(content)
    for tc in message.get('tool_calls') or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get('function')
        if not isinstance(fn, dict):
            continue
        name = fn.get('name')
        if isinstance(name, str) and name:
            parts.append(name)
        args = fn.get('arguments')
        if isinstance(args, str) and args:
            parts.append(args)
        elif isinstance(args, dict):
            parts.append(json.dumps(args, ensure_ascii=False))
    return '\n'.join(parts)


def _assistant_payload_chars(message: Dict[str, Any]) -> int:
    """Count assistant output characters (reasoning + content + tool_call payloads) for tokenizer-free OSL ratios."""
    total = len(_extract_reasoning_text(message))
    content = message.get('content')
    if isinstance(content, str):
        total += len(content)
    for tc in message.get('tool_calls') or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get('function')
        if not isinstance(fn, dict):
            continue
        name = fn.get('name')
        if isinstance(name, str):
            total += len(name)
        args = fn.get('arguments')
        if isinstance(args, str):
            total += len(args)
        elif isinstance(args, dict):
            total += len(json.dumps(args, ensure_ascii=False))
    return total


def _assistant_token_count(message: Dict[str, Any], tokenizer: Any) -> Optional[int]:
    """Estimate reference assistant token count (including reasoning) when a local HF tokenizer is available."""
    if tokenizer is None:
        return None
    text = _assistant_payload_text(message)
    if not text:
        return 0
    try:
        return len(tokenizer.encode(text, add_special_tokens=False))
    except Exception:
        return None


def _path_similarity(gt_paths: List[str], model_paths: List[str]) -> Optional[float]:
    """Soft symmetric Jaccard over repo target paths (1.0 exact, 0.5 parent-dir containment)."""
    if not gt_paths and not model_paths:
        return None
    if not gt_paths or not model_paths:
        return 0.0
    gt_set = set(gt_paths)
    model_set = set(model_paths)

    def _hit(path: str, others: Set[str]) -> float:
        if path in others:
            return 1.0
        for other in others:
            if path.startswith(other + '/') or other.startswith(path + '/'):
                return 0.5
        return 0.0

    g_hit = sum(_hit(p, model_set) for p in gt_set)
    m_hit = sum(_hit(p, gt_set) for p in model_set)
    inter = 0.5 * (g_hit + m_hit)
    union = len(gt_set) + len(model_set) - inter
    return inter / union if union else 0.0


def _set_jaccard(a: List[str], b: List[str]) -> float:
    set_a, set_b = set(a), set(b)
    union = set_a | set_b
    return len(set_a & set_b) / len(union) if union else 0.0


def score_agentic_replay(records: List[Dict[str, Any]], *, tokenizer: Any = None) -> Dict[str, Any]:
    """Score issued agentic replay turns against their paired reference assistant turns.

    Each item in *records* must contain:
    - ``conversation_id`` (str)
    - ``repeat`` (int, 1-indexed)
    - ``client_turn`` (int, original dataset message row number for the user/tool turn)
    - ``expected_assistant`` (dict)
    - ``model_message`` (dict | None)

    Optional:
    - ``turn`` (int, 1-based inference turn within the conversation, matching
      ``benchmark_data.db.turn_index``). When omitted, turns are numbered
      sequentially (1, 2, ...) per ``(conversation_id, repeat)``.
    """
    total_score = 0.0
    total_semantic_score = 0.0
    n_scored = 0
    n_observed = 0
    n_missing = 0
    n_tool_expected = 0
    n_tool_valid = 0
    completion_tokens_list: List[int] = []
    expected_tokens_list: List[int] = []
    paired_model_tokens: List[int] = []
    paired_expected_tokens: List[int] = []
    model_chars_list: List[int] = []
    gt_chars_list: List[int] = []
    domain_totals: Dict[str, float] = {'coding': 0.0, 'workflow': 0.0}
    domain_semantic_totals: Dict[str, float] = {'coding': 0.0, 'workflow': 0.0}
    domain_counts: Dict[str, int] = {'coding': 0, 'workflow': 0}
    per_turn: List[Dict[str, Any]] = []
    excluded_turns: List[Dict[str, Any]] = []
    seen_turn_counts: Dict[Tuple[str, int, str], int] = {}

    for rec in records:
        conversation_id = str(rec['conversation_id'])
        repeat_id = int(rec.get('repeat', 1))
        raw_trace_id = rec.get('trace_id')
        trace_id = str(raw_trace_id) if isinstance(raw_trace_id, str) and raw_trace_id else None
        client_turn = int(rec.get('client_turn', 0))
        ground_truth = rec.get('expected_assistant') or {}
        dataset_turn = int(ground_truth.get('_assistant_turn') or (client_turn + 1))
        trace_key = (conversation_id, repeat_id, trace_id or '')
        seen_turn_counts[trace_key] = seen_turn_counts.get(trace_key, 0) + 1
        turn_num = int(rec['turn']) if rec.get('turn') is not None else seen_turn_counts[trace_key]
        domain = _domain_for(conversation_id)

        if domain == 'workflow':
            gt_intents = _ground_truth_intents(ground_truth)
            has_gt = bool(gt_intents)
            gt_actions: List[str] = []
            gt_sem_actions: List[str] = []
            gt_targets: List[str] = []
        else:
            gt_intents = set()
            gt_actions = _bash_actions(ground_truth)
            gt_valid_tc, gt_sem_actions, gt_targets = _extract_coding_semantic(ground_truth)
            has_gt = bool(gt_actions) or gt_valid_tc

        if not has_gt:
            excl_row: Dict[str, Any] = {
                'conversation_id': conversation_id,
                'repeat': repeat_id,
                'turn': turn_num,
                'dataset_turn': dataset_turn,
                'domain': domain,
                'exclude_reason': 'no ground truth',
            }
            if trace_id is not None:
                excl_row['trace_id'] = trace_id
            excluded_turns.append(excl_row)
            continue

        model = rec.get('model_message')
        row: Dict[str, Any] = {
            'conversation_id': conversation_id,
            'repeat': repeat_id,
            'turn': turn_num,
            'dataset_turn': dataset_turn,
            'client_turn': client_turn,
            'domain': domain,
        }
        if trace_id is not None:
            row['trace_id'] = trace_id
        is_missing = model is None
        if is_missing:
            row['missing'] = True
            n_missing += 1
            model = {'role': 'assistant'}
        else:
            n_observed += 1

        gt_chars = _assistant_payload_chars(ground_truth)
        model_chars = 0 if is_missing else _assistant_payload_chars(model)
        row['gt_chars'] = gt_chars
        row['model_chars'] = model_chars
        if not is_missing:
            gt_chars_list.append(gt_chars)
            model_chars_list.append(model_chars)

        comp_tokens = rec.get('completion_tokens')
        if isinstance(comp_tokens, int) and comp_tokens >= 0:
            row['completion_tokens'] = comp_tokens
            if not is_missing:
                completion_tokens_list.append(comp_tokens)

        exp_tokens = _assistant_token_count(ground_truth, tokenizer)
        if exp_tokens is not None:
            row['expected_completion_tokens'] = exp_tokens
            expected_tokens_list.append(exp_tokens)
            if not is_missing and isinstance(comp_tokens, int) and comp_tokens >= 0:
                paired_model_tokens.append(comp_tokens)
                paired_expected_tokens.append(exp_tokens)

        if domain == 'workflow':
            model_intent = _model_intent(model)
            row['gt_intents'] = sorted(gt_intents)
            row['model_intent'] = model_intent
            score = 1.0 if model_intent in gt_intents else 0.0
            semantic_score = score
            if _has_valid_tool_call(ground_truth):
                tc_valid = (not is_missing) and _has_valid_tool_call(model)
                row['tool_call_valid'] = tc_valid
                n_tool_expected += 1
                n_tool_valid += int(tc_valid)
        else:
            model_actions = _bash_actions(model)
            row['gt_actions'] = gt_actions
            row['model_actions'] = model_actions
            gt_counts = Counter(gt_actions)
            model_counts = Counter(model_actions)
            union = sum((gt_counts | model_counts).values())
            score = sum((gt_counts & model_counts).values()) / union if union else 0.0

            model_valid_tc, model_sem_actions, model_targets = (
                (False, [], []) if is_missing else _extract_coding_semantic(model)
            )
            row['tool_call_valid'] = model_valid_tc
            n_tool_expected += 1
            n_tool_valid += int(model_valid_tc)
            row['gt_semantic_actions'] = gt_sem_actions
            row['model_semantic_actions'] = model_sem_actions
            row['gt_targets'] = gt_targets
            row['model_targets'] = model_targets

            action_sim = _set_jaccard(gt_sem_actions, model_sem_actions)
            path_sim = _path_similarity(gt_targets, model_targets)
            semantic_score = action_sim if path_sim is None else (0.6 * action_sim + 0.4 * path_sim)

        row['score'] = round(score, 4)
        row['semantic_score'] = round(semantic_score, 4)
        expected_snap = _compact_assistant_snapshot(ground_truth)
        if expected_snap is not None:
            row['expected_message'] = expected_snap
        if not is_missing:
            model_snap = _compact_assistant_snapshot(model)
            if model_snap is not None:
                row['model_message'] = model_snap
        per_turn.append(row)
        total_score += score
        total_semantic_score += semantic_score
        n_scored += 1
        domain_totals[domain] += score
        domain_semantic_totals[domain] += semantic_score
        domain_counts[domain] += 1

    final_score = round(total_score / n_scored, 4) if n_scored else None
    final_semantic = round(total_semantic_score / n_scored, 4) if n_scored else None
    validity_rate = round(n_tool_valid / n_tool_expected, 4) if n_tool_expected else None

    mean_gt_chars = round(sum(gt_chars_list) / len(gt_chars_list), 1) if gt_chars_list else None
    mean_model_chars = round(sum(model_chars_list) / len(model_chars_list), 1) if model_chars_list else None
    sum_gt_chars = sum(gt_chars_list)
    char_ratio = round(sum(model_chars_list) / sum_gt_chars, 4) if sum_gt_chars > 0 else None
    sum_paired_expected = sum(paired_expected_tokens)
    token_ratio = round(sum(paired_model_tokens) / sum_paired_expected, 4) if sum_paired_expected > 0 else None
    osl_summary: Dict[str, Any] = {
        'mean_completion_tokens': round(sum(completion_tokens_list) / len(completion_tokens_list), 2)
        if completion_tokens_list
        else None,
        'median_completion_tokens': round(float(statistics.median(completion_tokens_list)), 2)
        if completion_tokens_list
        else None,
        'mean_expected_completion_tokens': round(sum(expected_tokens_list) / len(expected_tokens_list), 2)
        if expected_tokens_list
        else None,
        'median_expected_completion_tokens': round(float(statistics.median(expected_tokens_list)), 2)
        if expected_tokens_list
        else None,
        'token_length_ratio': token_ratio,
        'mean_model_chars': mean_model_chars,
        'mean_gt_chars': mean_gt_chars,
        'char_length_ratio': char_ratio,
    }

    result: Dict[str, Any] = {
        'score': final_score,
        'semantic_score': final_semantic,
        'tool_call_validity_rate': validity_rate,
        'osl': osl_summary,
        'turns': {
            'issued': len(records),
            'expected': n_scored,
            'observed': n_observed,
            'missing': n_missing,
            'scored': n_scored,
            'excluded': len(excluded_turns),
        },
        'domains': {
            domain: {
                'score': round(domain_totals[domain] / domain_counts[domain], 4),
                'semantic_score': round(domain_semantic_totals[domain] / domain_counts[domain], 4),
                'scored': domain_counts[domain],
            }
            for domain in ('coding', 'workflow')
            if domain_counts[domain]
        },
        'per_turn': per_turn,
    }
    if excluded_turns:
        result['excluded_turns'] = excluded_turns
    return result


def format_inline_accuracy_table(report: Dict[str, Any]) -> str:
    """Format an inline accuracy report dict as a readable CLI/log table."""
    turns = report.get('turns') or {}
    score = report.get('score')
    sem_score = report.get('semantic_score')
    validity = report.get('tool_call_validity_rate')
    rows: List[List[Any]] = [
        [
            'Overall',
            f'{score * 100:.2f}%' if isinstance(score, (int, float)) else 'N/A',
            f'{sem_score * 100:.2f}%' if isinstance(sem_score, (int, float)) else 'N/A',
            f'{validity * 100:.1f}%' if isinstance(validity, (int, float)) else 'N/A',
            turns.get('scored', 0),
            turns.get('missing', 0),
            turns.get('excluded', 0),
        ]
    ]
    for domain, info in (report.get('domains') or {}).items():
        d_score = info.get('score')
        d_sem = info.get('semantic_score')
        rows.append(
            [
                domain,
                f'{d_score * 100:.2f}%' if isinstance(d_score, (int, float)) else 'N/A',
                f'{d_sem * 100:.2f}%' if isinstance(d_sem, (int, float)) else 'N/A',
                '-',
                info.get('scored', 0),
                '-',
                '-',
            ]
        )
    return tabulate(
        rows,
        headers=[
            'Scope',
            'MLPerf Score',
            'Semantic Score',
            'Tool-Call Valid',
            'Scored Turns',
            'Missing',
            'Excluded (no GT)',
        ],
        tablefmt='simple_grid',
    )
