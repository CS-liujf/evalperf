import asyncio
import time
import urllib.request
from typing import TYPE_CHECKING, Any, Optional

import aiohttp

from evalscope.perf.arguments import Arguments
from evalscope.perf.utils.benchmark_util import BenchmarkData, Metrics, is_stream_body
from evalscope.utils.argument_utils import SECRET_HEADER_KEYS, get_secret_value
from evalscope.utils.logger import get_logger

if TYPE_CHECKING:
    from evalscope.perf.plugin.api.base import ApiPluginBase

logger = get_logger()

# Fixed preflight policy for the pre-benchmark connection test. This is an internal
# health check, not a tunable: a misconfigured URL must fail in well under a minute
# rather than wait for --total-timeout (default 6h). Patch these constants in tests
# to shorten the waits.
_PREFLIGHT_DEADLINE = 60  # total wall-clock seconds for the whole probe
_PREFLIGHT_MAX_ATTEMPTS = 3  # hard cap on attempts regardless of time left
_PREFLIGHT_RETRY_INTERVAL = 2  # seconds between attempts (clamped to remaining time)
_PREFLIGHT_MAX_TOKENS = 8  # tiny output cap so preflight finishes fast even with ignore_eos=True


def _has_request_environment() -> bool:
    """Keep environment handling whenever an initial or redirected request could need it.

    With ``trust_env=True``, aiohttp looks up the netrc entry and the proxy for every request,
    each in a worker thread. Under load, these lookups delay each request before its headers
    go out, and the delay counts in TTFT. Disable these lookups only when no configuration
    could apply. A redirect may change both host and scheme, so checking only
    the initial URL would lose proxy settings or netrc authentication for its destination.
    """
    proxies = urllib.request.getproxies()
    if any(scheme in proxies for scheme in ('http', 'https', 'ws', 'wss')):
        return True
    credentials = aiohttp.helpers.netrc_from_env()
    return credentials is not None and bool(credentials.hosts)


class AioHttpClient:
    def __init__(
        self,
        args: Arguments,
        api_plugin: 'ApiPluginBase',
    ):
        self.url = args.url
        self.headers = {'user-agent': 'modelscope_bench', **self._get_runtime_headers(args.headers or {})}
        self.total_timeout = args.total_timeout if (args.total_timeout is None or args.total_timeout > 0) else None
        self.read_timeout = args.read_timeout if (args.read_timeout is None or args.read_timeout > 0) else None
        self.connect_timeout = args.connect_timeout if (args.connect_timeout is None or args.connect_timeout > 0) else None
        self.api_plugin = api_plugin

        # Configure connector similar to vLLM bench for better TTFT under load.
        _conn_limit = 0 if (args.parallel is None or args.parallel <= 0) else args.parallel
        connector = aiohttp.TCPConnector(
            limit=_conn_limit,  # 0 means no limit in aiohttp; use parallel as limit if set
            limit_per_host=_conn_limit,
            ttl_dns_cache=300,
            use_dns_cache=True,
            keepalive_timeout=60,
            enable_cleanup_closed=True,
            force_close=False,
            ssl=('https://' in self.url),
        )

        client_timeout = aiohttp.ClientTimeout(
            total=self.total_timeout, connect=self.connect_timeout, sock_read=self.read_timeout
        )

        self.client = aiohttp.ClientSession(
            connector=connector,
            trust_env=_has_request_environment(),
            timeout=client_timeout,
            trace_configs=[self._create_trace_config()] if args.debug else [],
        )

    @staticmethod
    def _get_runtime_headers(headers: dict) -> dict:
        return {key: get_secret_value(value) for key, value in headers.items()}

    async def __aenter__(self) -> 'AioHttpClient':
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if not self.client.closed:
            await self.client.close()

    def _create_trace_config(self):
        """Create trace configuration for debugging."""
        trace_config = aiohttp.TraceConfig()
        trace_config.on_request_start.append(self.on_request_start)
        trace_config.on_request_chunk_sent.append(self.on_request_chunk_sent)
        trace_config.on_response_chunk_received.append(self.on_response_chunk_received)
        return trace_config

    async def post(self, body, *, propagate_unexpected_errors: bool = False) -> BenchmarkData:
        """
        Send POST request and delegate response handling to API plugin.

        Returns:
            BenchmarkData: The benchmark data object containing request and response information.
        """
        start_time = time.perf_counter()
        evalperf_meta = body.pop('_evalperf_meta', None) if isinstance(body, dict) else None
        try:
            headers, request_id = self.api_plugin.extract_body_meta(body, self.headers)
            # Delegate the request processing to the API plugin
            output = await self.api_plugin.process_request(self.client, self.url, headers, body)
            if not output.success:
                if output.start_time <= 0:
                    output.start_time = start_time
                if output.completed_time < output.start_time:
                    output.completed_time = time.perf_counter()
            if request_id:
                output.request_id = request_id
            if isinstance(evalperf_meta, dict):
                if not output.trace_id and evalperf_meta.get('trace_id'):
                    output.trace_id = str(evalperf_meta['trace_id'])
                if not output.conversation_id and evalperf_meta.get('conversation_id'):
                    output.conversation_id = str(evalperf_meta['conversation_id'])
                if output.input_num_turns <= 0 and evalperf_meta.get('turn_index') is not None:
                    try:
                        t_idx = int(evalperf_meta['turn_index'])
                        if t_idx > 0:
                            output.input_num_turns = t_idx
                    except (TypeError, ValueError):
                        pass
            return output
        except asyncio.TimeoutError as e:
            err_msg = (
                f'TimeoutError: total_timeout={self.total_timeout}s, '
                f'connect_timeout={self.connect_timeout}s, read_timeout={self.read_timeout}s.'
            )
            if str(e):
                err_msg = f'{err_msg} ({e})'
            logger.error(f'{err_msg} Please set a longer timeout if expected.')
            return self._failure_record(body, err_msg, start_time, is_timeout=True)
        except aiohttp.ClientConnectionError as e:
            logger.error(e)
            return self._failure_record(body, str(e), start_time)
        except Exception as e:
            if propagate_unexpected_errors:
                raise
            logger.error(e)
            return self._failure_record(body, str(e), start_time)

    @staticmethod
    def _failure_record(body, error: str, start_time: float, *, is_timeout: bool = False) -> BenchmarkData:
        """Build a BenchmarkData for a request that never produced a response.

        The start time is captured before request preparation so failures cover
        the same lifecycle and use the same ``perf_counter()`` clock as successful
        requests.
        """
        return BenchmarkData(
            success=False,
            error=error,
            is_timeout=is_timeout,
            is_stream=is_stream_body(body),
            start_time=start_time,
            completed_time=time.perf_counter(),
        )

    @staticmethod
    async def on_request_start(session, context, params: aiohttp.TraceRequestStartParams):
        headers = {
            key: '**********' if str(key).lower() in SECRET_HEADER_KEYS else value
            for key, value in params.headers.items()
        }
        logger.debug(f'Starting request: <method={params.method}, url={params.url}, headers={headers}>')

    @staticmethod
    async def on_request_chunk_sent(session, context, params: aiohttp.TraceRequestChunkSentParams):
        method = params.method
        url = params.url
        chunk = params.chunk.decode('utf-8')
        max_length = 100
        if len(chunk) > 2 * max_length:
            truncated_chunk = f'{chunk[:max_length]}...{chunk[-max_length:]}'
        else:
            truncated_chunk = chunk
        logger.debug(f'Request sent: <{method=},  {url=}, {truncated_chunk=}>')

    @staticmethod
    async def on_response_chunk_received(session, context, params: aiohttp.TraceResponseChunkReceivedParams):
        method = params.method
        url = params.url
        chunk = params.chunk.decode('utf-8')
        max_length = 200
        if len(chunk) > 2 * max_length:
            truncated_chunk = f'{chunk[:max_length]}...{chunk[-max_length:]}'
        else:
            truncated_chunk = chunk
        logger.debug(f'Request received: <{method=},  {url=}, {truncated_chunk=}>')


def _summarize_error(raw: Any) -> str:
    text = str(raw or '').strip()
    if 'Traceback (most recent call last):' in text:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines:
            return lines[-1]
    return text


async def probe_connection(args: Arguments, api_plugin: 'ApiPluginBase') -> Optional[str]:
    """Run the preflight connection test.

    Returns:
        ``None`` when the connection test succeeds, or a human-readable failure
        reason string when it fails.
    """
    # Fixed internal preflight policy: a short total deadline, a small attempt cap, and a
    # short retry interval. A misconfigured URL must fail in well under a minute rather than
    # wait for --total-timeout (default 6h). --total-timeout stays scoped to a single request;
    # --no-test-connection remains the escape hatch to skip the probe entirely.
    deadline = time.monotonic() + _PREFLIGHT_DEADLINE

    # Building the request is deterministic and network-independent: a failure here
    # is a configuration error that retrying can never fix, so it happens once,
    # outside the retry loop, and the actionable error is allowed to propagate.
    messages = [{'role': 'user', 'content': 'hello'}] if args.apply_chat_template else 'hello'
    request = api_plugin.build_request(messages)
    if request is None:
        reason = (
            f'{type(api_plugin).__name__}.build_request() returned None, so the connection test '
            'has nothing to send. Please check the request options this API plugin requires.'
        )
        logger.error(reason)
        return reason

    # Cap probe output tokens for generation APIs so preflight finishes in seconds
    # even when max_tokens is unset/large or extra_args sets ignore_eos=True.
    if isinstance(request, dict) and not Metrics.is_input_only(args.api):
        token_cap_keys = ('max_tokens', 'max_completion_tokens', 'max_output_tokens')
        has_token_cap = False
        for key in token_cap_keys:
            if key in request:
                has_token_cap = True
                val = request[key]
                if isinstance(val, int) and not isinstance(val, bool) and val > _PREFLIGHT_MAX_TOKENS:
                    request[key] = _PREFLIGHT_MAX_TOKENS
        if not has_token_cap and hasattr(api_plugin, 'set_request_max_tokens'):
            try:
                api_plugin.set_request_max_tokens(request, _PREFLIGHT_MAX_TOKENS)
            except ValueError:
                pass
        min_tok = request.get('min_tokens')
        if isinstance(min_tok, int) and not isinstance(min_tok, bool) and min_tok > _PREFLIGHT_MAX_TOKENS:
            request['min_tokens'] = _PREFLIGHT_MAX_TOKENS

    async def attempt_connection():
        client = AioHttpClient(args, api_plugin)
        async with client:
            output = await client.post(request, propagate_unexpected_errors=True)
            return output

    def _log_failure(reason: str) -> str:
        logger.error(
            f'Connection test failed: {reason}. '
            f'Please check --url, --api and --model (or use --no-test-connection to skip).'
        )
        return reason

    last_error: Optional[str] = None
    for attempt in range(1, _PREFLIGHT_MAX_ATTEMPTS + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return _log_failure(f'deadline of {_PREFLIGHT_DEADLINE}s exceeded before attempt {attempt}')
        try:
            # Cap each attempt at the remaining time so a pending request is cancelled at the
            # deadline instead of waiting for --total-timeout.
            output = await asyncio.wait_for(attempt_connection(), timeout=remaining)
        except asyncio.TimeoutError:
            return _log_failure(f'request hung past the {_PREFLIGHT_DEADLINE}s deadline')
        except aiohttp.ClientConnectionError as e:
            last_error = str(e)
            logger.warning(f'Retrying... <{e}>')
        except Exception as e:
            return _log_failure(f'non-retryable {type(e).__name__}: {e}')
        else:
            if output.success:
                logger.info('Test connection successful.')
                return None
            # Only server-side failures and requests without an HTTP response are retryable.
            if output.status_code is not None and not 500 <= output.status_code < 600:
                return _log_failure(f'non-retryable HTTP {output.status_code}: {_summarize_error(output.error)}')
            last_error = _summarize_error(output.error)
            logger.warning(f'Retrying... <{output.error}>')

        if attempt < _PREFLIGHT_MAX_ATTEMPTS:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _log_failure(f'deadline of {_PREFLIGHT_DEADLINE}s exceeded after attempt {attempt}')
            await asyncio.sleep(min(_PREFLIGHT_RETRY_INTERVAL, remaining))

    detail = f': {last_error}' if last_error else ''
    return _log_failure(f'exhausted {_PREFLIGHT_MAX_ATTEMPTS} attempts within {_PREFLIGHT_DEADLINE}s{detail}')


async def test_connection(args: Arguments, api_plugin: 'ApiPluginBase') -> bool:
    return (await probe_connection(args, api_plugin)) is None
