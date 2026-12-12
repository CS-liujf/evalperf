import asyncio
import json
import os
import tempfile
import unittest
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

from evalscope.perf.arguments import Arguments
from evalscope.perf.core.strategies.multi_turn import MultiTurnStrategy
from evalscope.perf.multi_turn_benchmark import run_multi_turn_benchmark
from evalscope.perf.plugin.datasets.agentic_replay_verified import AgenticReplayVerifiedPlugin
from evalscope.perf.plugin.datasets.base import Conversation, Turn
from evalscope.perf.plugin.datasets.custom import CustomMultiTurnDatasetPlugin
from evalscope.perf.plugin.datasets.multi_turn import ShareGPTEnMultiTurnPlugin
from evalscope.perf.plugin.datasets.trie import TrieAgenticCodingPlugin
from evalscope.perf.utils.benchmark_util import BenchmarkData


def _make_conv(name: str, turns: int = 2) -> Conversation:
    return [
        Turn(
            messages=[{'role': 'user', 'content': f'{name}_t{i + 1}'}],
            conversation_id=name,
            is_final=(i == turns - 1),
        )
        for i in range(turns)
    ]


class _FakeApiPlugin:
    def __init__(self, _args: Any = None):
        pass

    def build_request(self, messages: List[Dict[str, Any]], _param: Any = None) -> Dict[str, Any]:
        return {'messages': list(messages)}

    def set_request_max_tokens(self, request: Dict[str, Any], max_tokens: int) -> None:
        request['max_tokens'] = max_tokens

    def parse_responses(self, responses: List[Dict[str, Any]], request: Any = None) -> Tuple[int, int, Optional[int]]:
        return 10, 5, 0


class _FakeClient:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    async def __aenter__(self) -> '_FakeClient':
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        pass

    async def post(self, request: Dict[str, Any]) -> BenchmarkData:
        self.calls.append(request)
        await asyncio.sleep(0)
        bd = BenchmarkData(request=request, is_stream=False)
        bd.success = True
        bd.generated_text = 'ok'
        bd.prompt_tokens = 10
        bd.completion_tokens = 5
        bd.cached_tokens = 0
        bd.response_messages = [{'choices': [{'message': {'content': 'ok'}}]}]
        bd.query_latency = 0.01
        return bd


class TestConversationIndicesValidation(unittest.TestCase):
    def test_1d_shorthand_and_canonical(self) -> None:
        args = Arguments(model='m', multi_turn=True, parallel=1, number=3, conversation_indices=[2, 5, 2])
        self.assertEqual(args.conversation_indices, [[2, 5, 2]])

        args2 = Arguments(model='m', multi_turn=True, parallel=[1], number=[3], conversation_indices=[[2, 5, 2]])
        self.assertEqual(args2.conversation_indices, [[2, 5, 2]])

    def test_2d_shorthand_and_canonical(self) -> None:
        args = Arguments(
            model='m',
            multi_turn=True,
            parallel=2,
            number=5,
            conversation_indices=[[1, 3, 5], [2, 4]],
        )
        self.assertEqual(args.conversation_indices, [[[1, 3, 5], [2, 4]]])

        args2 = Arguments(
            model='m',
            multi_turn=True,
            parallel=[2],
            number=[5],
            conversation_indices=[[[1, 3, 5], [2, 4]]],
        )
        self.assertEqual(args2.conversation_indices, [[[1, 3, 5], [2, 4]]])

    def test_mixed_sweep(self) -> None:
        args = Arguments(
            model='m',
            multi_turn=True,
            parallel=[1, 2, 4],
            number=[3, 4, 8],
            conversation_indices=[[2, 4, 6], [[1, 3], [2, 4]], None],
        )
        self.assertEqual(args.conversation_indices, [[2, 4, 6], [[1, 3], [2, 4]], None])

    def test_json_string_parsing(self) -> None:
        args = Arguments(
            model='m',
            multi_turn=True,
            parallel=1,
            number=3,
            conversation_indices='[1, 4, 7]',
        )
        self.assertEqual(args.conversation_indices, [[1, 4, 7]])

    def test_rejects_invalid_configs(self) -> None:
        # Requires multi_turn=True
        with self.assertRaises(ValueError):
            Arguments(model='m', multi_turn=False, parallel=1, number=2, conversation_indices=[1, 2])

        # Rejects 0-based or boolean values
        with self.assertRaises(ValueError):
            Arguments(model='m', multi_turn=True, parallel=1, number=2, conversation_indices=[0, 2])
        with self.assertRaises(ValueError):
            Arguments(model='m', multi_turn=True, parallel=1, number=2, conversation_indices=[True, 2])

        # Rejects nested worker count mismatch
        with self.assertRaises(ValueError):
            Arguments(
                model='m',
                multi_turn=True,
                parallel=[2],
                number=[3],
                conversation_indices=[[[1], [2], [3]]],
            )

        # Rejects total count mismatch
        with self.assertRaises(ValueError):
            Arguments(model='m', multi_turn=True, parallel=1, number=4, conversation_indices=[1, 2, 3])


class TestMultiTurnConversationSelection(unittest.TestCase):
    def test_2d_worker_pinned_dispatch_and_warmup(self) -> None:
        args = Arguments(
            model='m',
            multi_turn=True,
            parallel=2,
            number=5,
            warmup_num=1,
            conversation_indices=[[[1, 4, 1], [2, 3]]],
        )
        args.parallel = 2
        args.number = 5
        args.rate = -1
        args.conversation_indices = [[1, 4, 1], [2, 3]]

        pool = [_make_conv(f'trace_{i}', turns=2) for i in range(1, 5)]
        worker_convs = [[pool[0], pool[3], pool[0]], [pool[1], pool[2]]]
        warmup_convs = [pool[0]]
        queue: asyncio.Queue = asyncio.Queue()
        client = _FakeClient()

        strategy = MultiTurnStrategy(
            args=args,
            api_plugin=_FakeApiPlugin(),
            client=client,
            queue=queue,
            all_conversations=[c for w in worker_convs for c in w],
            worker_conversations=worker_convs,
            warmup_conversations=warmup_convs,
        )

        asyncio.run(strategy.run())

        items: List[BenchmarkData] = []
        while not queue.empty():
            items.append(queue.get_nowait())

        warmup_first_turns = [b for b in items if b.is_warmup and b.is_first_turn]
        self.assertEqual(len(warmup_first_turns), 1)

        measured_by_worker: Dict[int, List[str]] = {0: [], 1: []}
        for b in items:
            if not b.is_warmup and b.is_first_turn:
                measured_by_worker[b.worker_id].append(b.conversation_id)

        self.assertEqual(measured_by_worker[0], ['trace_1', 'trace_4', 'trace_1'])
        self.assertEqual(measured_by_worker[1], ['trace_2', 'trace_3'])

    def test_out_of_range_index_raises(self) -> None:
        pool = [_make_conv(f'trace_{i}', turns=1) for i in range(1, 4)]

        class _SmallDataset:
            def __init__(self, _args: Arguments):
                pass

            def build_messages(self):
                yield from pool

        args = Arguments(
            model='m',
            dataset='custom_multi_turn',
            multi_turn=True,
            parallel=1,
            number=2,
            conversation_indices=[1, 5],
        )
        args.parallel = 1
        args.number = 2
        args.conversation_indices = [1, 5]

        with patch('evalscope.perf.multi_turn_benchmark.ApiRegistry.get_class', return_value=_FakeApiPlugin), patch(
            'evalscope.perf.multi_turn_benchmark.DatasetRegistry.get_class', return_value=_SmallDataset
        ):
            with self.assertRaises(ValueError) as ctx:
                asyncio.run(run_multi_turn_benchmark(args))
            self.assertIn('out of range', str(ctx.exception))
            self.assertIn('only contains 3 conversation(s)', str(ctx.exception))

    def test_trie_assigns_1_based_conversation_ids(self) -> None:
        plugin = TrieAgenticCodingPlugin.__new__(TrieAgenticCodingPlugin)
        plugin.query_parameters = None
        plugin.tokenizer = None
        traces = [
            json.dumps(
                {
                    'input_prompt_length': 16,
                    'num_turns': 1,
                    'assistant_response_length': [8],
                    'tool_call_output_length': [8],
                    'tool_call_latency': [0.0],
                    'final_assistant_response_length': 8,
                }
            )
            for _ in range(3)
        ]
        with patch.object(plugin, '_synth_prompt', return_value='x'), patch.object(
            type(plugin), '_resolve_dataset_path', return_value='/dev/null'
        ), patch.object(type(plugin), 'dataset_line_by_line', return_value=iter(traces)):
            convs = list(plugin.build_messages())
        self.assertEqual([c[0].conversation_id for c in convs], ['trace_1', 'trace_2', 'trace_3'])

    def test_agentic_replay_preserves_file_order_when_indices_set(self) -> None:
        rows = []
        for idx, name in enumerate(['conv_a', 'conv_b', 'conv_c', 'conv_d', 'conv_e'], 1):
            rows.append({'conversation_id': name, 'turn': 1, 'role': 'user', 'content': f'q{idx}'})
            rows.append({'conversation_id': name, 'turn': 2, 'role': 'assistant', 'content': f'a{idx}'})

        with tempfile.NamedTemporaryFile('w', suffix='.jsonl', delete=False, encoding='utf-8') as f:
            for row in rows:
                f.write(json.dumps(row) + '\n')
            tmp_path = f.name

        try:
            # With conversation_indices and no explicit shuffle: keeps JSONL file order.
            args_ordered = Arguments(
                model='m',
                dataset='agentic_replay_verified',
                dataset_path=tmp_path,
                multi_turn=True,
                parallel=1,
                number=2,
                conversation_indices=[1, 3],
            )
            ordered_ids = [c[0].conversation_id for c in AgenticReplayVerifiedPlugin(args_ordered).build_messages()]
            self.assertEqual(ordered_ids, ['conv_a', 'conv_b', 'conv_c', 'conv_d', 'conv_e'])

            # With explicit dataset_args={'shuffle': True}: honors shuffle even with conversation_indices.
            args_shuffled = Arguments(
                model='m',
                dataset='agentic_replay_verified',
                dataset_path=tmp_path,
                dataset_args={'shuffle': True, 'seed': 42},
                multi_turn=True,
                parallel=1,
                number=2,
                conversation_indices=[1, 3],
            )
            shuffled_ids = [c[0].conversation_id for c in AgenticReplayVerifiedPlugin(args_shuffled).build_messages()]
            self.assertNotEqual(shuffled_ids, ordered_ids)
        finally:
            os.unlink(tmp_path)

    def test_custom_and_sharegpt_multi_turn_assign_trace_ids(self) -> None:
        custom_lines = [
            json.dumps([{'role': 'user', 'content': 'hi 1'}, {'role': 'assistant', 'content': 'ok'}]),
            json.dumps([{'role': 'user', 'content': 'hi 2'}, {'role': 'assistant', 'content': 'ok'}]),
        ]
        custom_args = Arguments(model='m', dataset='custom_multi_turn', dataset_path='/dev/null', multi_turn=True)
        custom_plugin = CustomMultiTurnDatasetPlugin(custom_args)
        with patch.object(type(custom_plugin), 'dataset_line_by_line', return_value=iter(custom_lines)):
            custom_convs = list(custom_plugin.build_messages())
        self.assertEqual([c[0].conversation_id for c in custom_convs], ['trace_1', 'trace_2'])

        sg_lines = [
            json.dumps({'conversation': [{'human': 'hello 1', 'assistant': 'ok'}]}),
            json.dumps({'conversation': [{'human': 'hello 2', 'assistant': 'ok'}]}),
        ]
        sg_args = Arguments(model='m', dataset='share_gpt_en_multi_turn', dataset_path='/dev/null', multi_turn=True)
        sg_plugin = ShareGPTEnMultiTurnPlugin(sg_args)
        with patch.object(type(sg_plugin), 'dataset_line_by_line', return_value=iter(sg_lines)):
            sg_convs = list(sg_plugin.build_messages())
        self.assertEqual([c[0].conversation_id for c in sg_convs], ['trace_1', 'trace_2'])


if __name__ == '__main__':
    unittest.main()
