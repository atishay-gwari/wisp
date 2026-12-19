# executor/agent_runner.py — compatibility shim that re-exports AgentRunner under the old import path.
# Used by: main.py, bench/run_bench.py.
# Rule: patch executor/runner.py, dispatch.py or ui/tooltip.py, not this shim.
from executor.runner import AgentRunner, _TOOL_LABELS, _TTS_TEMPLATES  # noqa: F401
