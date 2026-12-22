"""Web API and chat page.

    uvicorn sql_agent.api:app --port 8000

POST /api/ask           -> the full answer as JSON
GET  /api/ask/stream    -> the agent's steps as server-sent events, then the answer
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .agent import MAX_ATTEMPTS, build_agent
from .llm import get_llm
from .schema import SchemaIndex

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
MAX_QUESTION_CHARS = 500


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=MAX_QUESTION_CHARS)


def _json_value(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    if isinstance(value, timedelta):
        return value.total_seconds() / 86400
    return value


def final_payload(state: dict) -> dict:
    """What the page shows once the agent is done."""
    payload = {
        "status": state.get("status", "failed"),
        "answer": state.get("answer", ""),
        "sql": state.get("sql", ""),
        "tables": state.get("tables", []),
        "attempts": state.get("attempts", 0),
        "tokens": {"input": state.get("input_tokens", 0), "output": state.get("output_tokens", 0)},
    }
    if result := state.get("result"):
        payload["columns"] = result.columns
        payload["rows"] = [[_json_value(v) for v in row] for row in result.rows]
    return payload


def describe_step(node: str, update: dict, state: dict) -> str | None:
    """A short, human-readable line for each step of the graph."""
    if node == "find_tables":
        return "Found tables: " + ", ".join(update["tables"])
    if node == "write_sql":
        if update.get("status") == "refused":
            return "Decided not to answer"
        return f"Wrote SQL (attempt {update['attempts']} of {MAX_ATTEMPTS})"
    if node == "check_sql":
        return f"Check failed: {update['error']}" if update.get("error") else "SQL passed the safety checks"
    if node == "run_sql":
        if update.get("error"):
            return f"Database error: {update['error'].splitlines()[0]}"
        return f"Ran the query: {len(update['result'].rows)} rows"
    if node == "write_answer":
        return "Wrote the answer"
    return None


def create_app(agent_factory: Callable | None = None) -> FastAPI:
    """Tests pass a factory that builds the agent with a fake model."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        load_dotenv()
        app.state.agent = (agent_factory or (lambda: build_agent(get_llm(), SchemaIndex.from_database())))()
        yield

    app = FastAPI(title="SQL agent", lifespan=lifespan)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.post("/api/ask")
    def ask(body: AskRequest) -> dict:
        # A plain `def` endpoint runs in a worker thread, so the slow model call does not block the server.
        return final_payload(app.state.agent.invoke({"question": body.question}))

    @app.get("/api/ask/stream")
    def ask_stream(question: str = Query(min_length=3, max_length=MAX_QUESTION_CHARS)):
        def events() -> Iterator[str]:
            state: dict = {"question": question}
            try:
                for chunk in app.state.agent.stream(state, stream_mode="updates"):
                    for node, update in chunk.items():
                        state |= update or {}
                        if text := describe_step(node, update or {}, state):
                            yield f"event: step\ndata: {json.dumps({'text': text})}\n\n"
                yield f"event: done\ndata: {json.dumps(final_payload(state))}\n\n"
            except Exception:
                log.exception("Agent failed for question %r", question)
                yield f"event: done\ndata: {json.dumps({'status': 'failed', 'answer': 'Something went wrong. Please try again.'})}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


app = create_app()
