"""Talks to the free LLMs. If one is out of quota or down, the next one takes over."""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from openai import APIError, AsyncOpenAI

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


class LLMUnavailable(Exception):
    pass


@dataclass
class Reply:
    message: dict  # the assistant message, ready to add to the history
    model_index: int
    input_tokens: int
    output_tokens: int


def _for_provider(messages: list[dict], base_url: str) -> list[dict]:
    """Gemini adds a private 'extra_content' field to tool calls. Groq rejects it, so remove it there."""
    if base_url == GEMINI:
        return messages
    return [
        m | {"tool_calls": [{k: v for k, v in c.items() if k != "extra_content"} for c in m["tool_calls"]]}
        if m.get("tool_calls")
        else m
        for m in messages
    ]


async def _stream(index: int, messages: list[dict], tools: list[dict], on_text: Callable[[str], None]) -> Reply:
    base_url, model = MODELS[index]
    key = settings.gemini_api_key if base_url == GEMINI else settings.groq_api_key
    text, calls, usage = "", {}, None

    async with AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0, timeout=15) as client:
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

    for index in range(start, len(MODELS)):
        try:
            return await _stream(index, messages, tools, show)
        except APIError as error:
            log.warning("%s failed: %s", MODELS[index][1], str(error)[:200])
            if shown:  # the user already saw half an answer, so do not start a second one
                break
    raise LLMUnavailable
