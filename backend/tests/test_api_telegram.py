from fastapi.testclient import TestClient

import app.main as main
from app.config import settings
from app.telegram_bot import TelegramBot, split_message
from conftest import FakeLLM


def client(monkeypatch, key=""):
    monkeypatch.setattr(main, "make_llm", lambda s: FakeLLM())
    monkeypatch.setattr(settings, "app_access_key", key)
    return TestClient(main.app)


def test_web_chat_flow(monkeypatch):
    with client(monkeypatch) as c:
        assert c.get("/health").json() == {"status": "ok"}
        new = c.post("/add-new").json()
        sid = new["sessionId"]
        reply = c.post("/chat", json={"role": "user", "content": "hello", "sessionId": sid}).json()
        assert reply["reply"] == "ok" and reply["topic"] == "Test Chat Title"
        assert reply["usage"]["model_calls"] == 2  # answer + chat title
        assert reply["sources"] == []
        history = c.get("/chat-history").json()["history"]
        assert history[0]["sessionId"] == sid
        msgs = c.post("/chat-history-messages", json={"role": "user", "content": "", "sessionId": sid}).json()
        assert [m["role"] for m in msgs["messages"]] == ["user", "assistant"]
        assert c.post("/delete-chat", json={"chat_id": sid}).json() == {"deleted": True}
        assert c.post("/delete-chat", json={"chat_id": sid}).status_code == 404


def test_memory_routes(monkeypatch):
    with client(monkeypatch) as c:
        mem = c.post("/memories", json={"content": "Likes black coffee", "category": "preference"}).json()
        assert mem["created"]
        assert c.get("/memories").json()["memories"][0]["content"] == "Likes black coffee"
        assert c.delete(f"/memories/{mem['id']}").json() == {"deleted": True}


def test_access_key_required_when_set(monkeypatch):
    with client(monkeypatch, key="s3cret") as c:
        assert c.get("/chat-history").status_code == 401
        assert c.get("/chat-history", headers={"X-Access-Key": "wrong"}).status_code == 401
        assert c.get("/chat-history", headers={"X-Access-Key": "s3cret"}).status_code == 200
        assert c.get("/health").status_code == 200


def test_split_message():
    parts = split_message("line\n" * 2000, limit=1000)
    assert all(len(p) <= 1000 for p in parts) and "".join(parts).count("line") == 2000


async def test_telegram_rejects_strangers_and_answers_owner(monkeypatch):
    from test_harness import make_agent

    agent = make_agent(FakeLLM())
    monkeypatch.setattr(settings, "telegram_allowed_user_ids", ["42"])
    monkeypatch.setattr(settings, "telegram_bot_token", "test-token")
    bot = TelegramBot(settings, agent)
    sent = []

    async def fake_call(method, **kwargs):
        sent.append((method, kwargs.get("json", {})))
        return {"ok": True, "result": {"message_id": len(sent)}}

    bot.call = fake_call

    def update(user_id, text):
        return {"update_id": 1, "message": {"chat": {"id": 1000}, "from": {"id": user_id}, "text": text}}

    await bot._handle(update(7, "hi"))
    assert "private assistant" in sent[-1][1]["text"]
    assert agent.short_term.list_sessions() == []

    await bot._handle(update(42, "hello jarvis"))
    assert [k["text"] for m, k in sent if m == "sendMessage"][-1] == "ok"  # streamed first
    final = [k["text"] for m, k in sent if m == "editMessageText"][-1]
    assert final.startswith("ok") and "Tokens:" in final  # then edited with the footer
    sessions = agent.short_term.list_sessions()
    assert len(sessions) == 1 and sessions[0]["channel"] == "telegram"

    await bot._handle(update(42, "/new"))
    await bot._handle(update(42, "second chat"))
    assert len(agent.short_term.list_sessions()) == 2
    await bot.http.aclose()


def test_chat_stream_sse(monkeypatch):
    import json

    with client(monkeypatch) as c:
        sid = c.post("/add-new").json()["sessionId"]
        with c.stream("POST", "/chat/stream", json={"role": "user", "content": "hi", "sessionId": sid}) as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
        assert events[0] == {"type": "session", "sessionId": sid}
        assert events[1] == {"type": "text", "delta": "ok"}
        done = events[-1]
        assert done["type"] == "done" and done["reply"] == "ok" and done["usage"]["total_tokens"] >= 100
        msgs = c.post("/chat-history-messages", json={"content": "", "sessionId": sid}).json()["messages"]
        assert msgs[1]["usage"]["model_calls"] == 2  # usage is stored with the reply for the UI


def test_railway_without_access_key_fails_closed(monkeypatch):
    monkeypatch.setattr(settings, "on_railway", True)
    with client(monkeypatch, key="") as c:
        assert c.get("/chat-history").status_code == 503
        assert c.get("/health").status_code == 200
    monkeypatch.setattr(settings, "on_railway", False)
