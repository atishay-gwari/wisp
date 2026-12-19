# ai/agent.py — compatibility shim: re-exports the public API for older imports.
# The code lives in ai/loop.py, llm.py, history.py, prompts.py, coords.py (patch THOSE, not this).

from ai.loop import run_agent, _args_summary
from ai.prompts import SYSTEM_PROMPT, SYSTEM_PROMPT_ELEMENTS
from ai.llm import (TOOLS, ELEMENT_MODE_TOOLS, ELEMENT_TOOLS, UI_NEUTRAL_TOOLS,
                    _get_client, _call_with_retry)
from ai.history import (_COMPRESS_AFTER, _compress_history, _prune_old_screenshots,
                        _expire_element_lists, _image_parts)
from ai.coords import _COORD_KEYS, _normalize_coords, _args_to_screen, _result_to_image
