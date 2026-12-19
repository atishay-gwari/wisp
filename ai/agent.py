# ai/agent.py — compatibility shim that re-exports the agent API under the old import path.
# Used by: executor/runner.py, bench/run_bench.py.
# Rule: patch ai/loop.py, llm.py, history.py, prompts.py or coords.py, not this shim.

from ai.loop import run_agent, _args_summary
from ai.prompts import SYSTEM_PROMPT, SYSTEM_PROMPT_ELEMENTS
from ai.llm import (TOOLS, ELEMENT_MODE_TOOLS, ELEMENT_TOOLS, UI_NEUTRAL_TOOLS,
                    _get_client, _call_with_retry)
from ai.history import (_COMPRESS_AFTER, _compress_history, _prune_old_screenshots,
                        _expire_element_lists, _image_parts)
from ai.coords import _COORD_KEYS, _normalize_coords, _args_to_screen, _result_to_image
