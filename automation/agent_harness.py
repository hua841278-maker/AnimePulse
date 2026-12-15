"""Shared bounded execution; editorial meaning belongs to each domain adapter."""
import asyncio
import math
from dataclasses import dataclass

from editorial_runtime import consume, remaining_seconds


HARNESS_VERSION = 'content-harness-v1'
Continue = object()


class HarnessTimeout(asyncio.TimeoutError):
    """The controller stopped waiting, distinct from a source's own timeout."""


@dataclass(frozen=True)
class Done:
    value: object


@dataclass(frozen=True)
class ToolSpec:
    handler: object
    argument: str
    timeout_seconds: float = 180

    def __post_init__(self):
        if not callable(self.handler) or self.argument not in ('query', 'url', 'topic', 'slug', 'skill'):
            raise ValueError('tool requires a callable and a public read argument')
        if (isinstance(self.timeout_seconds, bool) or not isinstance(self.timeout_seconds, (int, float))
                or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0):
            raise ValueError('tool timeout must be positive and finite')


class AgentHarness:
    """Drive domain steps and execute explicitly registered read-only tools.

    The provider adapter accounts for actual model requests, including retries.
    This runner charges tools exactly once and never resets a caller's budget.
    """

    def __init__(self, *, stage, seconds, tools=None, metadata=None):
        if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
                or not math.isfinite(seconds) or seconds < 0):
            raise ValueError('runner timeout must be finite and nonnegative')
        self.stage = stage
        self.metadata = dict(metadata or {})
        self.tools = dict(tools or {})
        if any(not isinstance(value, ToolSpec) for value in self.tools.values()):
            raise ValueError('only registered ToolSpec values are allowed')
        self.started = asyncio.get_running_loop().time()
        self.deadline = self.started + min(seconds, remaining_seconds())

    def remaining(self):
        return max(0, min(self.deadline - asyncio.get_running_loop().time(), remaining_seconds()))

    def _check_time(self):
        value = self.remaining()
        if value <= 0:
            raise HarnessTimeout()
        return value

    async def run(self, step, *, has_next, exhausted):
        from harness_trace import trace_span
        with trace_span(self.stage, harness_version=HARNESS_VERSION, **self.metadata) as span:
            while has_next():
                self._check_time()
                result = await step()
                self._check_time()
                if isinstance(result, Done):
                    if isinstance(result.value, dict):
                        span.update(decision=result.value.get('decision'), verdict=result.value.get('verdict'))
                    return result.value
                if result is not Continue:
                    raise ValueError('domain step must return Continue or Done')
            raise exhausted()

    async def call_model(self, function, *args, _prompt_metadata=None, **kwargs):
        from harness_trace import trace_span
        timeout = self._check_time()
        # The caller owns its public prompt's local call counter and repair policy.
        with trace_span(self.stage, kind='model', **(_prompt_metadata or {})):
            value = await asyncio.wait_for(function(*args, **kwargs), timeout=timeout)
            self._check_time()
            return value

    async def call_prompt(self, function, bundle, user_prompt, **kwargs):
        """Apply the adapter's registered prompt without changing tools or budgets."""
        if bundle.role != self.stage:
            raise ValueError("prompt role must match the harness stage")
        return await self.call_model(
            function, bundle.system, bundle.with_skills(user_prompt),
            _prompt_metadata=bundle.trace_metadata(), **kwargs,
        )

    async def call_tool(self, action, *, observation_id=None):
        from harness_trace import trace_span
        name, arguments = action.get('action'), action.get('arguments')
        spec = self.tools.get(name)
        if spec is None or not isinstance(arguments, dict) or set(arguments) != {spec.argument}:
            raise ValueError('tool action is not registered or has unexpected arguments')
        value = arguments[spec.argument]
        if not isinstance(value, str) or not value.strip() or len(value) > 4000:
            raise ValueError('tool argument must be nonblank text within 4000 characters')
        timeout = min(self._check_time(), spec.timeout_seconds)
        with trace_span(self.stage, kind='tool', tool_name=name, arguments=arguments,
                        observation_id=observation_id) as span:
            consume('tool')
            def invoke():
                try:
                    return True, spec.handler(value)
                except Exception as exc:
                    return False, exc
            try:
                ok, result = await asyncio.wait_for(asyncio.to_thread(invoke), timeout=timeout)
            except asyncio.TimeoutError:
                raise HarnessTimeout() from None
            if not ok:
                raise result
            self._check_time()
            status = 'ok'
            if isinstance(result, dict):
                status = result.get('status') or ('error' if 'error' in result else 'ok')
            elif result == []:
                status = 'empty'
            span.update(result_status=status)
            return result
