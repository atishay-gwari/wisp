# ai/llm.py — OpenRouter client, tool schemas offered to the model, retry and model fallback chain.
# Used by: ai/loop.py, bench/run_bench.py.

import logging
import time
from typing import Optional

import config
from openai import (OpenAI, APIError, APIStatusError, APITimeoutError, BadRequestError,
                    InternalServerError, NotFoundError, RateLimitError)
from ai import tools as registry

log = logging.getLogger("assistant-cursor")

_client: Optional[OpenAI] = None

def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=config.OPENROUTER_API_KEY,
            base_url="https://openrouter.ai/api/v1",
            timeout=60.0,
            max_retries=1,      # our own chain handles the rest; SDK retries multiply the wait
        )
    return _client

# Tool schemas come from the registry (ai/tools.py).
TOOLS = registry.schemas("legacy")
ELEMENT_MODE_TOOLS = registry.schemas("element")       # what the model gets in element mode
ELEMENT_TOOLS = registry.element_only_schemas()

UI_NEUTRAL_TOOLS = registry.neutral_names()


_MAX_BACKOFF = 30.0


_UNAVAILABLE_MODELS: set = set()    # models the server said are gone; skipped for the process
_NO_MODEL_MSG = ("no configured model is available on OpenRouter — "
                 "update AI_MODEL / MODEL_FALLBACKS in config.py")
_BAD_MODEL_WORDS = ("invalid", "unavailable", "not available", "not found", "no longer",
                    "does not exist", "not a valid")


def _is_permanent_model_error(e: Exception) -> bool:
    """404, or a 400 whose message says the model itself is invalid/unavailable."""
    if isinstance(e, NotFoundError):
        return True
    if isinstance(e, BadRequestError):
        msg = str(getattr(e, "message", e)).lower()
        return "model" in msg and any(w in msg for w in _BAD_MODEL_WORDS)
    return False


def _is_server_error(e: Exception) -> bool:
    """5xx from the provider: retrying the same model rarely helps, so move on to the next one."""
    return isinstance(e, InternalServerError) or (
        isinstance(e, APIStatusError) and getattr(e, "status_code", 0) >= 500)


def _call_with_retry(client, messages, on_status, tools=None):
    """
    Retry the primary model twice on transient errors before walking the
    fallback chain — a momentary rate limit shouldn't downgrade the model.
    A model that is permanently gone (404 / invalid-model 400) is never retried and is
    skipped on later calls. Raises RuntimeError if no configured model is available.
    """
    chain = [config.AI_MODEL] + list(config.MODEL_FALLBACKS)
    if all(m in _UNAVAILABLE_MODELS for m in chain):
        raise RuntimeError(_NO_MODEL_MSG)
    attempts = [config.AI_MODEL, config.AI_MODEL] + list(config.MODEL_FALLBACKS)
    delay = 2.0
    server_failed: set = set()      # models that just returned 5xx: not retried within this call

    def skip():
        return _UNAVAILABLE_MODELS | server_failed

    for i, model in enumerate(attempts):
        if model in skip():
            continue
        # Nothing usable after this attempt -> a failure here is final.
        last = not any(m not in skip() for m in attempts[i + 1:])
        try:
            return client.chat.completions.create(
                model=model,
                messages=messages,
                tools=TOOLS if tools is None else tools,
                tool_choice="auto",
                max_tokens=4096,
            )
        except RateLimitError:
            if last:
                return None
            on_status(f"Rate limited — retrying in {int(delay)}s…")
        except APITimeoutError:
            if last:
                return None
            on_status(f"Timeout — retrying ({i + 2}/{len(attempts)})…")
        except APIError as e:
            if _is_server_error(e):
                server_failed.add(model)
                nxt = next((m for m in attempts[i + 1:] if m not in skip()), None)
                if nxt is None:
                    return None
                on_status(f"Server error — switching to {nxt.split('/')[-1]}…")
                continue            # no backoff: a different model is a different endpoint
            if _is_permanent_model_error(e):
                _UNAVAILABLE_MODELS.add(model)
                log.warning("model %s is unavailable, skipping it from now on: %s",
                            model, getattr(e, "message", e))
                if all(m in _UNAVAILABLE_MODELS for m in chain):
                    raise RuntimeError(_NO_MODEL_MSG) from e
                if last:
                    return None
                nxt = next(m for m in attempts[i + 1:] if m not in skip())
                on_status(f"{model.split('/')[-1]} unavailable — switching to "
                          f"{nxt.split('/')[-1]}…")
                continue            # no backoff: the next model is a different endpoint
            if last:
                return None
            nxt = next(m for m in attempts[i + 1:] if m not in skip())
            on_status("API error — retrying…" if nxt == model
                      else f"API error — switching to {nxt.split('/')[-1]}…")
        time.sleep(delay)
        delay = min(delay * 2, _MAX_BACKOFF)
    return None

