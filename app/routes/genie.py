import asyncio
import json
import logging
from collections.abc import AsyncIterator

from anyio import to_thread
from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.db import SessionLocal
from app.genie.agent import run_turn
from app.genie.llm import LLMUnavailable
from app.models import Chat
from app.routes.deps import DB, Bearer, CurrentUser
from app.schemas import ChatIn, ChatLine, ProfileOut

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/genie", tags=["genie"])


def save_history(user_id: str, messages: list[dict]) -> None:
    with SessionLocal() as db:
        db.merge(Chat(user_id=user_id, messages=messages))
        db.commit()


@router.post("/chat")
def chat(data: ChatIn, user: CurrentUser, bearer: Bearer, db: DB) -> StreamingResponse:
    """Streams one JSON event per line: text, tool, tool_result, error, done."""
    saved = db.get(Chat, user.id)
    history = saved.messages if saved else []
    profile = ProfileOut.model_validate(user, from_attributes=True)

    async def events() -> AsyncIterator[str]:
        # The agent runs in its own task and puts events in a queue, so it always finishes
        # and saves the chat, even if the browser disconnects half way.
        queue: asyncio.Queue[dict | None] = asyncio.Queue()

        async def work() -> None:
            try:
                messages = await run_turn(profile, bearer.credentials, history, data.message, queue.put_nowait)
                await to_thread.run_sync(save_history, profile.id, messages)
            except LLMUnavailable:
                queue.put_nowait({"type": "error", "message": "Genie's AI is busy. Please try again in a minute."})
            except Exception:
                log.exception("Genie turn failed")
                queue.put_nowait({"type": "error", "message": "Something went wrong. Please try again."})
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(work())
        while (event := await queue.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"
        await task

    return StreamingResponse(events(), media_type="application/x-ndjson")


@router.get("/history")
def read_history(user: CurrentUser, db: DB) -> list[ChatLine]:
    saved = db.get(Chat, user.id)
    messages = saved.messages if saved else []
    return [ChatLine(role=m["role"], text=m["content"]) for m in messages if m["role"] != "tool" and m["content"]]


@router.delete("/history", status_code=204)
def clear_history(user: CurrentUser, db: DB) -> None:
    if saved := db.get(Chat, user.id):
        db.delete(saved)
        db.commit()
