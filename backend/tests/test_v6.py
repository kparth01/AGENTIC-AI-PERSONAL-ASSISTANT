"""v6 web app features: projects, chat search, model choice, settings, attachments, tool toggles."""
import base64
import json

from sqlalchemy import create_engine, inspect, text

import app.main as main
from app.config import settings
from conftest import FakeLLM
from fastapi.testclient import TestClient
from test_web import make_pdf


def client(monkeypatch, llm=None):
    llm = llm or FakeLLM()
    monkeypatch.setattr(main, "make_llm", lambda s: llm)
    monkeypatch.setattr(settings, "app_access_key", "")
    return TestClient(main.app), llm


def stream(c, body):
    with c.stream("POST", "/chat/stream", json=body) as r:
        assert r.status_code == 200
        return [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_projects_chats_and_search(monkeypatch):
    c, llm = client(monkeypatch)
    with c:
        proj = c.post("/projects", json={"name": "Trip to Japan", "instructions": "Prices in SGD."}).json()
        pid = proj["projectId"]
        assert c.get("/projects").json()["projects"][0]["name"] == "Trip to Japan"

        events = stream(c, {"content": "find ryokan in Kyoto", "projectId": pid})
        assert events[0]["type"] == "session"
        sid = events[0]["sessionId"]
        assert events[-1]["type"] == "done"
        # Project instructions reach the model.
        assert "Trip to Japan" in llm.calls[0]["system"] and "Prices in SGD." in llm.calls[0]["system"]

        chats = c.get("/chats", params={"project_id": pid}).json()["chats"]
        assert [x["sessionId"] for x in chats] == [sid] and chats[0]["projectId"] == pid

        hits = c.get("/chats/search", params={"q": "ryokan kyoto"}).json()["results"]
        assert hits[0]["sessionId"] == sid and "ryokan" in hits[0]["snippet"]
        assert c.get("/chats/search", params={"q": "nothing-like-this"}).json()["results"] == []

        assert c.patch(f"/chats/{sid}", json={"topic": "Kyoto stay"}).json()["topic"] == "Kyoto stay"
        assert c.patch(f"/chats/{sid}", json={"projectId": ""}).json()["projectId"] is None
        assert c.patch(f"/chats/{sid}", json={"projectId": pid}).json()["projectId"] == pid

        # Deleting a project keeps its chats.
        assert c.delete(f"/projects/{pid}").json() == {"deleted": True}
        detail = c.get(f"/chats/{sid}").json()
        assert detail["projectId"] is None and [m["role"] for m in detail["messages"]] == ["user", "assistant"]
        assert c.delete(f"/chats/{sid}").json() == {"deleted": True}
        assert c.get(f"/chats/{sid}").status_code == 404


def test_model_choice_and_settings(monkeypatch):
    monkeypatch.setattr(settings, "available_models", ["gpt-4.1-mini", "gpt-4.1"])
    monkeypatch.setattr(settings, "main_model", "gpt-4.1-mini")
    c, llm = client(monkeypatch)
    with c:
        models = c.get("/models").json()
        assert [m["id"] for m in models["models"]] == ["gpt-4.1-mini", "gpt-4.1"]
        assert models["default"] == "gpt-4.1-mini"

        sid = c.post("/chats", json={}).json()["sessionId"]
        stream(c, {"content": "hi", "sessionId": sid, "model": "gpt-4.1"})
        assert llm.calls[0]["model"] == "gpt-4.1"
        stream(c, {"content": "again", "sessionId": sid})  # the chat remembers its model
        answer_calls = [x for x in llm.calls if x["tools"] is not None]
        assert answer_calls[-1]["model"] == "gpt-4.1"
        stream(c, {"content": "bad", "sessionId": sid, "model": "not-a-model"})
        assert [x for x in llm.calls if x["tools"] is not None][-1]["model"] == "gpt-4.1"
        assert c.get(f"/chats/{sid}").json()["messages"][-1]["model"] == "gpt-4.1"

        assert c.put("/settings", json={"default_model": "nope"}).status_code == 400
        saved = c.put("/settings", json={"owner_name": "PK", "custom_instructions": "Answer in bullet points.",
                                         "default_model": "gpt-4.1"}).json()
        assert saved == {"owner_name": "PK", "custom_instructions": "Answer in bullet points.",
                         "default_model": "gpt-4.1"}
        assert c.get("/models").json()["default"] == "gpt-4.1"
        stream(c, {"content": "hello"})  # new chat uses the new default and the instructions
        last = [x for x in llm.calls if x["tools"] is not None][-1]
        assert last["model"] == "gpt-4.1"
        assert "personal AI assistant of PK" in last["system"] and "Answer in bullet points." in last["system"]


def test_attachments_text_pdf_image(monkeypatch):
    c, llm = client(monkeypatch)
    with c:
        txt = c.post("/attachments", json={"name": "notes.md", "data": b64(b"# Budget\nFlights: 900 SGD")}).json()
        assert txt["kind"] == "text"
        pdf = c.post("/attachments", json={"name": "visa.pdf", "mime": "application/pdf",
                                           "data": b64(make_pdf("Visa rules for Japan"))}).json()
        png = c.post("/attachments", json={"name": "shot.png", "mime": "image/png",
                                           "data": b64(b"\x89PNG\r\n\x1a\nfake")}).json()
        assert png["kind"] == "image"
        bad = c.post("/attachments", json={"name": "a.exe", "data": b64(b"MZ\x00\x01")})
        assert bad.status_code == 400 and "can read" in bad.json()["detail"]
        assert c.post("/attachments", json={"name": "x.txt", "data": "!!notbase64"}).status_code == 400

        events = stream(c, {"content": "", "attachments": [txt["id"], pdf["id"], png["id"]]})
        sid = events[0]["sessionId"]
        user = llm.calls[0]["messages"][-1]
        assert "Flights: 900 SGD" in user["content"] and "Visa rules for Japan" in user["content"]
        assert user["images"][0]["mime"] == "image/png"

        # The UI sees the file names, not the extracted text; the next turn still has the text.
        first = c.get(f"/chats/{sid}").json()["messages"][0]
        assert [a["name"] for a in first["attachments"]] == ["notes.md", "visa.pdf", "shot.png"]
        assert "model_content" not in first
        stream(c, {"content": "and the total?", "sessionId": sid})
        history = [x for x in llm.calls if x["tools"] is not None][-1]["messages"]
        assert "Flights: 900 SGD" in history[0]["content"]


def test_tool_groups_can_be_switched_off(monkeypatch):
    c, llm = client(monkeypatch)
    with c:
        stream(c, {"content": "no web please", "disabledTools": ["web"]})
        names = {t["name"] for t in llm.calls[0]["tools"]}
        assert "web_search" not in names and "web_fetch" not in names and "calculate" in names


def test_init_db_adds_new_columns_to_old_tables(tmp_path, monkeypatch):
    import app.db as db

    old = create_engine(f"sqlite:///{tmp_path}/old.db")
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE chats (id INTEGER PRIMARY KEY, session_id VARCHAR(255), topic VARCHAR(255),"
                          " channel VARCHAR(32), external_id VARCHAR(64), messages TEXT, summary TEXT,"
                          " summarized_upto INTEGER, created_at DATETIME, updated_at DATETIME)"))
    monkeypatch.setattr(db, "engine", old)
    db.init_db()
    columns = {col["name"] for col in inspect(old).get_columns("chats")}
    assert {"project_id", "model"} <= columns
    assert "projects" in inspect(old).get_table_names()
    db.init_db()  # running again is a no-op
