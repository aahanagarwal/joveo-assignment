"""Groq access with a fallback chain.

Every structured call walks the model list: a model that rate-limits, is decommissioned,
or returns output that fails Pydantic validation is retried once, then the next model is tried.
"""
from __future__ import annotations

import logging
import re
import time
from typing import TypeVar

from langchain_groq import ChatGroq
from pydantic import BaseModel

from scout import config

log = logging.getLogger("scout.llm")
T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    pass


def chat(model: str) -> ChatGroq:
    return ChatGroq(model=model, temperature=0, max_retries=3, timeout=60)


def _retry_after(err: Exception) -> float | None:
    """Seconds Groq asks us to wait on a tokens-per-minute 429, or None if it is not a wait-able limit."""
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", str(err))
    if "Rate limit reached" not in str(err) or not m:
        return None
    return int(m.group(1) or 0) * 60 + float(m.group(2))


def structured_call(schema: type[T], messages: list, models: list[str] | None = None, strict_json: bool = False) -> T:
    """strict_json: use JSON-schema decoding on gpt-oss (best for large list outputs); tool-call JSON otherwise."""
    errors = []
    for model in models or config.MODELS:
        method = "json_schema" if strict_json and "gpt-oss" in model else "function_calling"
        runnable = chat(model).with_structured_output(schema, method=method)
        for attempt in range(2):
            try:
                out = runnable.invoke(messages)
                if out is None:
                    raise ValueError("empty structured output")
                return out
            except Exception as e:  # malformed JSON, validation error, 429, model gone
                errors.append(f"{model}#{attempt + 1}: {type(e).__name__}: {str(e)[:160]}")
                log.warning("structured call failed: %s", errors[-1])
                wait = _retry_after(e)
                if wait is not None and wait <= 30:   # per-minute budget: waiting beats a weaker fallback model
                    time.sleep(wait + 0.5)
    raise LLMUnavailable("; ".join(errors[-3:]))


def tool_model(tools: list, models: list[str] | None = None):
    """Model with tools bound; falls back across the chain on errors."""
    chain = [chat(m).bind_tools(tools) for m in (models or config.MODELS)]
    return chain[0].with_fallbacks(chain[1:]) if len(chain) > 1 else chain[0]
