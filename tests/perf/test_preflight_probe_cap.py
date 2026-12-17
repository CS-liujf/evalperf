import asyncio
import unittest
from typing import Any, Dict, List
from unittest.mock import patch

from evalscope.perf.arguments import Arguments
from evalscope.perf.core import http_client
from evalscope.perf.utils.benchmark_util import BenchmarkData


class _CapturingClient:
    sent: List[Dict[str, Any]] = []

    def __init__(self, _args: Any, _api_plugin: Any) -> None:
        pass

    async def __aenter__(self) -> '_CapturingClient':
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        pass

    async def post(self, request: Dict[str, Any], propagate_unexpected_errors: bool = False) -> BenchmarkData:
        type(self).sent.append(dict(request))
        bd = BenchmarkData(request=request, is_stream=False)
        bd.success = True
        return bd


class _StubPlugin:
    def __init__(self, payload: Dict[str, Any]) -> None:
        self._payload = payload

    def build_request(self, _messages: Any, _param: Any = None) -> Dict[str, Any]:
        return dict(self._payload)

    def set_request_max_tokens(self, request: Dict[str, Any], max_tokens: int) -> None:
        request['max_tokens'] = max_tokens


class TestPreflightProbeTokenCap(unittest.TestCase):
    def setUp(self) -> None:
        _CapturingClient.sent = []

    def test_sets_small_max_tokens_when_unset_with_ignore_eos(self) -> None:
        args = Arguments(model='m', api='openai', max_output_tokens=None, extra_args={'ignore_eos': True})
        plugin = _StubPlugin({'model': 'm', 'messages': [{'role': 'user', 'content': 'hello'}], 'ignore_eos': True})
        with patch.object(http_client, 'AioHttpClient', _CapturingClient):
            err = asyncio.run(http_client.probe_connection(args, plugin))
        self.assertIsNone(err)
        self.assertEqual(_CapturingClient.sent[0]['max_tokens'], http_client._PREFLIGHT_MAX_TOKENS)
        self.assertTrue(_CapturingClient.sent[0]['ignore_eos'])

    def test_caps_large_max_and_min_tokens(self) -> None:
        args = Arguments(model='m', api='openai', max_output_tokens=2048, min_output_tokens=512)
        plugin = _StubPlugin({'model': 'm', 'max_tokens': 2048, 'min_tokens': 512})
        with patch.object(http_client, 'AioHttpClient', _CapturingClient):
            err = asyncio.run(http_client.probe_connection(args, plugin))
        self.assertIsNone(err)
        self.assertEqual(_CapturingClient.sent[0]['max_tokens'], http_client._PREFLIGHT_MAX_TOKENS)
        self.assertEqual(_CapturingClient.sent[0]['min_tokens'], http_client._PREFLIGHT_MAX_TOKENS)

    def test_preserves_smaller_max_tokens(self) -> None:
        args = Arguments(model='m', api='openai', max_output_tokens=2)
        plugin = _StubPlugin({'model': 'm', 'max_tokens': 2})
        with patch.object(http_client, 'AioHttpClient', _CapturingClient):
            err = asyncio.run(http_client.probe_connection(args, plugin))
        self.assertIsNone(err)
        self.assertEqual(_CapturingClient.sent[0]['max_tokens'], 2)

    def test_does_not_inject_max_tokens_for_input_only_api(self) -> None:
        args = Arguments(model='m', api='openai_embedding')
        plugin = _StubPlugin({'model': 'm', 'input': 'hello'})
        with patch.object(http_client, 'AioHttpClient', _CapturingClient):
            err = asyncio.run(http_client.probe_connection(args, plugin))
        self.assertIsNone(err)
        self.assertNotIn('max_tokens', _CapturingClient.sent[0])


if __name__ == '__main__':
    unittest.main()
