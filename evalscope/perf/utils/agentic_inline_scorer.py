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
from collections import Counter
from typing import Any, Dict, List, Optional, Set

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


def _bash_actions(turn: Dict[str, Any]) -> List[str]:
    tool_calls = turn.get('tool_calls')
    if not isinstance(tool_calls, (list, tuple)):
        return []

    actions: List[str] = []
    for tool_call in tool_calls:
        if not isinstance(tool_call, dict):
            continue
        fn = tool_call.get('function') or {}
        if not isinstance(fn, dict) or fn.get('name') != 'bash':
            continue
        args = fn.get('arguments')
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                continue
        if not isinstance(args, dict):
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


def score_agentic_replay(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Score issued agentic replay turns against their paired reference assistant turns.

    Each item in *records* must contain:
    - ``conversation_id`` (str)
    - ``repeat`` (int, 1-indexed)
    - ``client_turn`` (int)
    - ``expected_assistant`` (dict)
    - ``model_message`` (dict | None)
    """
    total_score = 0.0
    n_scored = 0
    n_observed = 0
    n_missing = 0
    domain_totals: Dict[str, float] = {'coding': 0.0, 'workflow': 0.0}
    domain_counts: Dict[str, int] = {'coding': 0, 'workflow': 0}
    per_turn: List[Dict[str, Any]] = []
    excluded_turns: List[Dict[str, Any]] = []

    for rec in records:
        conversation_id = str(rec['conversation_id'])
        repeat_id = int(rec.get('repeat', 1))
        client_turn = int(rec.get('client_turn', 0))
        ground_truth = rec.get('expected_assistant') or {}
        assistant_turn = int(ground_truth.get('_assistant_turn') or (client_turn + 1))
        domain = _domain_for(conversation_id)

        if domain == 'workflow':
            gt_intents = _ground_truth_intents(ground_truth)
            has_gt = bool(gt_intents)
            gt_actions: List[str] = []
        else:
            gt_intents = set()
            gt_actions = _bash_actions(ground_truth)
            has_gt = bool(gt_actions)

        if not has_gt:
            excluded_turns.append(
                {
                    'conversation_id': conversation_id,
                    'repeat': repeat_id,
                    'turn': assistant_turn,
                    'domain': domain,
                    'exclude_reason': 'no ground truth',
                }
            )
            continue

        model = rec.get('model_message')
        row: Dict[str, Any] = {
            'conversation_id': conversation_id,
            'repeat': repeat_id,
            'turn': assistant_turn,
            'client_turn': client_turn,
            'domain': domain,
        }
        if model is None:
            row['missing'] = True
            n_missing += 1
            model = {'role': 'assistant'}
        else:
            n_observed += 1

        if domain == 'workflow':
            model_intent = _model_intent(model)
            row['gt_intents'] = sorted(gt_intents)
            row['model_intent'] = model_intent
            score = 1.0 if model_intent in gt_intents else 0.0
        else:
            model_actions = _bash_actions(model)
            row['gt_actions'] = gt_actions
            row['model_actions'] = model_actions
            gt_counts = Counter(gt_actions)
            model_counts = Counter(model_actions)
            union = sum((gt_counts | model_counts).values())
            score = sum((gt_counts & model_counts).values()) / union if union else 0.0

        row['score'] = round(score, 4)
        per_turn.append(row)
        total_score += score
        n_scored += 1
        domain_totals[domain] += score
        domain_counts[domain] += 1

    final_score = round(total_score / n_scored, 4) if n_scored else None
    result: Dict[str, Any] = {
        'score': final_score,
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
    rows: List[List[Any]] = [
        [
            'Overall',
            f'{score * 100:.2f}%' if isinstance(score, (int, float)) else 'N/A',
            turns.get('scored', 0),
            turns.get('missing', 0),
            turns.get('excluded', 0),
        ]
    ]
    for domain, info in (report.get('domains') or {}).items():
        d_score = info.get('score')
        rows.append(
            [
                domain,
                f'{d_score * 100:.2f}%' if isinstance(d_score, (int, float)) else 'N/A',
                info.get('scored', 0),
                '-',
                '-',
            ]
        )
    return tabulate(
        rows,
        headers=['Scope', 'Inline Accuracy', 'Scored Turns', 'Missing', 'Excluded (no GT)'],
        tablefmt='simple_grid',
    )
