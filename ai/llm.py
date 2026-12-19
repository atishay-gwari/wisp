# ai/llm.py — OpenRouter client, tool schemas offered to the model, retry and model fallback chain.
# Used by: ai/loop.py, bench/run_bench.py.

import time
from typing import Optional

import config
from openai import OpenAI, APIError, APITimeoutError, RateLimitError
from ai import tools as registry

_client: Optional[OpenAI] = None

def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=config.OPENROUTER_API_KEY,
            base_url="https://openrouter.ai/api/v1",
            timeout=60.0,
        )
    return _client

# Tool schemas come from the registry (ai/tools.py).
TOOLS = registry.schemas("legacy")
ELEMENT_MODE_TOOLS = registry.schemas("element")       # what the model gets in element mode
ELEMENT_TOOLS = registry.element_only_schemas()

UI_NEUTRAL_TOOLS = registry.neutral_names()


_MAX_BACKOFF = 30.0


def _call_with_retry(client, messages, on_status, tools=None):
    """
    Retry the primary model twice on transient errors before walking the
    fallback chain — a momentary rate limit shouldn't downgrade the model.
    """
    attempts = [config.AI_MODEL, config.AI_MODEL] + list(config.MODEL_FALLBACKS)
    delay = 2.0
    last = len(attempts) - 1

    for i, model in enumerate(attempts):
        try:
            return client.chat.completions.create(
                model=model,
                messages=messages,
                tools=TOOLS if tools is None else tools,
                tool_choice="auto",
                max_tokens=4096,
            )
        except RateLimitError:
            if i == last:
                return None
            on_status(f"Rate limited — retrying in {int(delay)}s…")
        except APITimeoutError:
            if i == last:
                return None
            on_status(f"Timeout — retrying ({i + 2}/{len(attempts)})…")
        except APIError:
            if i == last:
                return None
            nxt = attempts[i + 1]
            on_status("API error — retrying…" if nxt == model
                      else f"API error — switching to {nxt.split('/')[-1]}…")
        time.sleep(delay)
        delay = min(delay * 2, _MAX_BACKOFF)
    return None

