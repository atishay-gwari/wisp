"""Patch targets after the ai/agent.py split: the loop must read llm.* through the module."""
import pytest

from ai import llm
from bench.run_bench import Patcher, install_call_counter
from tests.test_agent_loop import Rec, ctx, reply, setup, tc  # noqa: F401  (fixtures)
from types import SimpleNamespace as NS


def test_call_counter_counts_loop_model_calls(setup, ctx):
    client = setup([reply([tc("done", {"summary": "ok"})])])
    patcher = Patcher()
    try:
        counter = install_call_counter(NS(llm=llm), patcher)
        from ai.loop import run_agent
        rec = Rec()
        run_agent("B64", "task", ctx, 2048, 1152, rec.on_tool_call,
                  rec.statuses.append, lambda: False)
        assert counter["n"] > 0
    finally:
        patcher.restore()


def test_conftest_blocks_real_openai():
    assert llm._client is None
    with pytest.raises(RuntimeError, match="real input blocked"):
        llm.OpenAI(api_key="x")
