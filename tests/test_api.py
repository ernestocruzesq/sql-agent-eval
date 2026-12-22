import json
from datetime import datetime
from decimal import Decimal

from fastapi.testclient import TestClient

from sql_agent.agent import build_agent
from sql_agent.api import create_app
from sql_agent.db import QueryResult

from .test_agent import GOOD, INDEX, FakeLLM, draft


def client(*drafts, rows=None):
    result = QueryResult(["year", "revenue"], rows or [(2024, Decimal("10.5")), (2025, Decimal("3"))])
    app = create_app(lambda: build_agent(FakeLLM(*drafts), INDEX, execute=lambda sql: result))
    return TestClient(app)


def events(response) -> list[tuple[str, dict]]:
    out = []
    for block in response.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_page_and_health():
    with client(GOOD) as c:
        assert "Ask the Adventure Works database" in c.get("/").text
        assert c.get("/healthz").json() == {"status": "ok"}


def test_ask_returns_answer_sql_and_json_safe_rows():
    with client(GOOD, rows=[(datetime(2024, 1, 2), Decimal("1.25"))]) as c:
        body = c.post("/api/ask", json={"question": "Revenue per year?"}).json()
    assert body["status"] == "answered"
    assert body["answer"] == "There are 7 customers."
    assert body["sql"].endswith("LIMIT 200")
    assert body["columns"] == ["year", "revenue"] and body["rows"] == [["2024-01-02", 1.25]]


def test_stream_reports_each_step_then_the_answer():
    with client(draft("SELECT TOP 5 * FROM sales.customer"), GOOD) as c:
        response = c.get("/api/ask/stream", params={"question": "How many customers are there?"})
    assert response.headers["content-type"].startswith("text/event-stream")
    steps = [data["text"] for kind, data in events(response) if kind == "step"]
    assert steps[0].startswith("Found tables: sales.customer")
    assert any(s.startswith("Check failed:") for s in steps)       # the first draft used TOP
    assert "Wrote SQL (attempt 2 of 3)" in steps
    assert "Ran the query: 2 rows" in steps
    kind, final = events(response)[-1]
    assert kind == "done" and final["status"] == "answered" and final["attempts"] == 2


def test_refusal_has_no_sql_or_rows():
    with client(draft("", can_answer=False)) as c:
        response = c.get("/api/ask/stream", params={"question": "Delete everything"})
    kind, final = events(response)[-1]
    assert final["status"] == "refused" and final["sql"] == "" and "rows" not in final


def test_questions_are_validated():
    with client(GOOD) as c:
        assert c.post("/api/ask", json={"question": "x"}).status_code == 422
        assert c.get("/api/ask/stream", params={"question": "y" * 501}).status_code == 422
