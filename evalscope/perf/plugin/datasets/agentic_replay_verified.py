# Adapted from MLCommons Endpoints AgenticInferenceDataset schema (Apache-2.0).
# Source reference: https://github.com/mlcommons/endpoints
#   (src/inference_endpoint/dataset_manager/agentic_inference_dataset.py)
"""Fixed-history multi-turn agentic replay dataset with inline verification.

Reads flat JSONL trajectory files following the MLPerf Agentic Inference schema
(such as ``agentic_combined.jsonl`` or ``agentic_coding_2.5h.jsonl``), where
each line represents one message row with ``conversation_id``, ``turn``, and
``role`` (``user`` / ``assistant`` / ``tool``).

For each client turn (``user`` or ``tool``), the plugin pre-builds the exact
fixed conversation history (including recorded assistant tool calls and tool
results), attaches the active ``tools`` declaration and ``X-Session-ID`` header,
and pairs the turn with the following reference ``assistant`` row so that
inline accuracy scoring can verify every scorable turn once the run finishes.
"""

from __future__ import annotations

import json
import os
import random
from collections import defaultdict
from typing import Any, Dict, Iterator, List, Optional

from evalscope.perf.arguments import Arguments
from evalscope.perf.plugin.datasets.base import Conversation, DatasetPluginBase, Message, Turn
from evalscope.perf.plugin.datasets.dataset_args import BaseDatasetArgs
from evalscope.perf.plugin.registry import register_dataset
from evalscope.utils.logger import get_logger

logger = get_logger()


class AgenticReplayVerifiedArgs(BaseDatasetArgs):
    """Typed ``--dataset-args`` for :class:`AgenticReplayVerifiedPlugin`."""

    enable_salt: bool = False
    """Inject deterministic 4-hex-char ``[salt: xxxx]`` markers around system prompts."""

    inject_tool_delay: bool = False
    """Sleep for each turn's recorded ``delay_seconds`` before sending the request."""

    shuffle: bool = True
    """Shuffle conversation order deterministically before dispatching."""

    seed: int = 42
    """Random seed used when ``shuffle`` is enabled."""


def _expand_tool_results(row: Dict[str, Any]) -> List[Message]:
    """Expand a ``role: 'tool'`` row's ``tool_results`` array into OpenAI tool messages."""
    tool_results = row.get('tool_results')
    if not isinstance(tool_results, list):
        return []
    messages: List[Message] = []
    for i, result in enumerate(tool_results):
        if not isinstance(result, dict):
            raise ValueError(
                f'tool_results[{i}] in conversation {row.get("conversation_id")!r} '
                f'turn {row.get("turn")} must be a dict, got {type(result).__name__}'
            )
        tool_call_id = result.get('tool_call_id')
        if tool_call_id is None:
            raise ValueError(
                f'tool_results[{i}] in conversation {row.get("conversation_id")!r} '
                f'turn {row.get("turn")} is missing required field "tool_call_id"'
            )
        content = result.get('content')
        messages.append(
            {
                'role': 'tool',
                'tool_call_id': str(tool_call_id),
                'content': '' if content is None else str(content),
            }
        )
    return messages


def _format_row_messages(row: Dict[str, Any]) -> List[Message]:
    """Convert one flat JSONL row into one or more OpenAI message dicts."""
    if row.get('role') == 'tool':
        expanded = _expand_tool_results(row)
        if expanded:
            return expanded
    msg: Message = {}
    for key in ('role', 'content', 'name', 'tool_calls', 'reasoning_content', 'tool_call_id'):
        val = row.get(key)
        if val is not None:
            msg[key] = val
    if msg.get('role') == 'assistant' and 'tool_calls' in msg and 'content' not in msg:
        msg['content'] = None
    return [msg] if msg.get('role') else []


def _extract_turn_max_tokens(row: Dict[str, Any]) -> Optional[int]:
    for key in ('max_completion_tokens', 'max_new_tokens', 'max_tokens'):
        val = row.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            return val
    return None


@register_dataset('agentic_replay_verified')
class AgenticReplayVerifiedPlugin(DatasetPluginBase):
    """Fixed-history multi-turn agentic replay with per-turn inline verification."""

    dataset_path_usage = 'required'
    requires_tokenizer = False
    requires_multi_turn = True
    args_schema = AgenticReplayVerifiedArgs

    def __init__(self, query_parameters: Arguments):
        super().__init__(query_parameters)
        if not query_parameters.multi_turn:
            raise ValueError('agentic_replay_verified requires multi_turn=True; enable multi-turn mode.')
        if not query_parameters.dataset_path:
            raise ValueError(
                'agentic_replay_verified requires --dataset-path pointing to an agentic replay JSONL file.'
            )
        if not os.path.isfile(query_parameters.dataset_path):
            raise FileNotFoundError(f'Dataset file not found: {query_parameters.dataset_path}')

    def _build_conversation(self, conversation_id: str, rows: List[Dict[str, Any]]) -> Conversation:
        parsed_args: AgenticReplayVerifiedArgs = self.dataset_args
        rows.sort(key=lambda r: int(r.get('turn') or 0))

        # System prompt is typically carried on the first user row.
        system_content: Optional[str] = None
        for row in rows:
            sys_val = row.get('system')
            if isinstance(sys_val, str) and sys_val:
                system_content = sys_val
                break

        history: List[Message] = []
        if system_content:
            history.append({'role': 'system', 'content': system_content})

        turns: List[Turn] = []
        active_tools: Optional[List[Dict[str, Any]]] = None

        for idx, row in enumerate(rows):
            role = row.get('role')
            row_msgs = _format_row_messages(row)
            if isinstance(row.get('tools'), list):
                active_tools = row['tools']

            if role in ('user', 'tool'):
                turn_num = int(row.get('turn') or (idx + 1))
                snapshot = [dict(m) for m in history] + [dict(m) for m in row_msgs]
                history.extend(row_msgs)

                # Pair with the immediately following assistant turn (if present) as ground truth.
                expected_assistant: Optional[Dict[str, Any]] = None
                if idx + 1 < len(rows) and rows[idx + 1].get('role') == 'assistant':
                    next_row = rows[idx + 1]
                    expected_assistant = {
                        **next_row,
                        '_assistant_turn': int(next_row.get('turn') or (turn_num + 1)),
                    }

                delay_s: Optional[float] = None
                if parsed_args.inject_tool_delay:
                    raw_delay = row.get('delay_seconds')
                    if isinstance(raw_delay, (int, float)) and not isinstance(raw_delay, bool) and raw_delay > 0:
                        delay_s = float(raw_delay)

                turns.append(
                    Turn(
                        messages=snapshot,
                        max_tokens=_extract_turn_max_tokens(row),
                        tool_call_latency=delay_s,
                        rid=conversation_id,
                        fixed_history=True,
                        tools=active_tools,
                        extra_headers={'X-Session-ID': conversation_id},
                        expected_assistant=expected_assistant,
                        conversation_id=conversation_id,
                        turn_number=turn_num,
                        enable_salt=bool(parsed_args.enable_salt),
                    )
                )
            else:
                history.extend(row_msgs)

        if turns:
            turns[-1].is_final = True
        return turns

    def build_messages(self) -> Iterator[Conversation]:
        parsed_args: AgenticReplayVerifiedArgs = self.dataset_args
        path = self.query_parameters.dataset_path

        rows_by_conv: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        conv_order: List[str] = []

        with open(path, 'r', encoding='utf-8') as f:
            for line_no, raw_line in enumerate(f, 1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f'Invalid JSON on line {line_no} of {path}: {exc}') from exc
                if not isinstance(row, dict):
                    raise ValueError(f'Line {line_no} of {path} must be a JSON object')
                conv_id = row.get('conversation_id')
                role = row.get('role')
                if conv_id is None or not role:
                    raise ValueError(f'Line {line_no} of {path} must include "conversation_id" and "role"')
                conv_key = str(conv_id)
                if conv_key not in rows_by_conv:
                    conv_order.append(conv_key)
                rows_by_conv[conv_key].append(row)

        explicit_shuffle = isinstance(self.query_parameters.dataset_args, dict) and (
            'shuffle' in self.query_parameters.dataset_args
        )
        should_shuffle = parsed_args.shuffle and (
            self.query_parameters.conversation_indices is None or explicit_shuffle
        )
        if parsed_args.shuffle and not should_shuffle:
            logger.info(
                'conversation_indices is set; preserving JSONL conversation order '
                '(pass dataset_args={"shuffle": true} to index into the shuffled order).'
            )
        if should_shuffle:
            rng = random.Random(parsed_args.seed)
            rng.shuffle(conv_order)

        min_turns = max(1, int(self.query_parameters.min_turns or 1))
        for conv_id in conv_order:
            conversation = self._build_conversation(conv_id, rows_by_conv[conv_id])
            if len(conversation) < min_turns:
                continue
            yield conversation
