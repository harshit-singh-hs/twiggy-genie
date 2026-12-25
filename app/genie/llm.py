"""Talks to the free LLMs. If one is out of quota or down, the next one takes over."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from openai import APIError, AsyncOpenAI, BadRequestError

from app.config import settings

log = logging.getLogger(__name__)

GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai/"
GROQ = "https://api.groq.com/openai/v1"

# In order of preference. Each model has its own daily quota.
MODELS = [
    (GEMINI, "gemini-3.5-flash-lite"),
    (GEMINI, "gemini-3.1-flash-lite"),
    (GROQ, "openai/gpt-oss-120b"),
    (GROQ, "qwen/qwen3.8-27b"),
]

# The free tiers sometimes hang, so give up after this many silent seconds.
TIMEOUT = 8
# A model that failed is skipped for this many seconds. Limits are per minute, so it soon recovers.
REST = 30
# If every model fails, wait this many seconds and try them all once more.
SECOND_ROUND = 10
_resting_until: dict[int, float] = {}

# Google's documented placeholder for a tool call that another model made.
UNSIGNED = {"extra_content": {"google": {"thought_signature": "skip_thought_signature_validator"}}}


class LLMUnavailable(Exception):
    pass


@dataclass
class Reply:
    message: dict  # the assistant message, ready to add to the history
    model_index: int
    input_tokens: int
    output_tokens: int


def _for_provider(messages: list[dict], base_url: str) -> list[dict]:
    """Gemini signs its tool calls in an 'extra_content' field. Groq rejects that field, and Gemini
    rejects calls without it, so translate when a chat moves from one to the other."""
    ready = []
    for m in messages:
        calls = m.get("tool_calls")
        if calls and base_url == GROQ:
            m = m | {"tool_calls": [{k: v for k, v in c.items() if k != "extra_content"} for c in calls]}
        elif calls and "extra_content" not in calls[0]:
            m = m | {"tool_calls": [calls[0] | UNSIGNED, *calls[1:]]}
        ready.append(m)
    return ready


async def _stream(index: int, messages: list[dict], tools: list[dict], on_text: Callable[[str], None]) -> Reply:
    base_url, model = MODELS[index]
    key = settings.gemini_api_key if base_url == GEMINI else settings.groq_api_key
    text, calls, usage = "", {}, None

    async with AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0, timeout=TIMEOUT) as client:
        stream = await client.chat.completions.create(
            model=model,
            messages=_for_provider(messages, base_url),
            tools=tools,
            stream=True,
            stream_options={"include_usage": True},
        )
        async for chunk in stream:
            usage = chunk.usage or usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                text += delta.content
                on_text(delta.content)
            for part in delta.tool_calls or []:
                # Groq numbers its tool calls and may send one in pieces. Gemini sends whole ones, unnumbered.
                slot = len(calls) if part.index is None else part.index
                if slot not in calls:
                    calls[slot] = part.model_dump(exclude_none=True, exclude={"index"}) | {"type": "function"}
                    calls[slot]["function"].setdefault("arguments", "")
                elif part.function and part.function.arguments:
                    calls[slot]["function"]["arguments"] += part.function.arguments

    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = list(calls.values())
    return Reply(message, index, usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0)


async def ask(messages: list[dict], tools: list[dict], on_text: Callable[[str], None], start: int = 0) -> Reply:
    """One LLM call. 'start' keeps a turn on the model that already answered part of it."""
    shown = False

    def show(piece: str) -> None:
        nonlocal shown
        shown = True
        on_text(piece)

    choices = [*range(start, len(MODELS)), *range(start)]
    for wait in (0, SECOND_ROUND):
        await asyncio.sleep(wait)
        awake = [i for i in choices if _resting_until.get(i, 0) <= time.monotonic()]
        for index in awake or choices:
            try:
                return await _stream(index, messages, tools, show)
            except APIError as error:
                log.warning("%s failed: %s", MODELS[index][1], str(error)[:200])
                if not isinstance(error, BadRequestError):  # a bad request is about this chat, not the model
                    _resting_until[index] = time.monotonic() + REST
                if shown:  # the user already saw half an answer, so do not start a second one
                    raise LLMUnavailable from error
    raise LLMUnavailable
