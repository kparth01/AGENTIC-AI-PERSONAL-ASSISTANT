"""v9: documents are chunked, embedded and searched; vectors are purged after 90 days; code comes back as a zip."""
import base64
import hashlib
import io
import re
import zipfile
from datetime import timedelta

import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

import app.main as main
from app.config import settings
from app.db import Document, DocumentChunk, SessionLocal, utcnow
from app.harness.agent import format_footer
from app.llm.base import LLMResponse
from app.rag import DocumentStore, FileStore, build_zip, chunk_text
from app.tools.rag_tools import make_rag_tools
from app.llm.base import ToolCall
from conftest import FakeLLM, tool_call
from test_harness import make_agent


class FakeEmbedder:
    """Bag-of-words hashing: texts that share words get similar vectors. No network."""

    model = "fake-embed"

    def __init__(self):
        self.calls = 0

    async def embed(self, texts):
        self.calls += 1
        out = []
        for t in texts:
            v = np.zeros(64, dtype=np.float32)
            for w in re.findall(r"[a-z0-9]+", t.lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1
            out.append(v.tolist())
        return out


HANDBOOK = """# Leave policy

Employees get 18 days of annual leave. Unused leave carries over up to 5 days.

# Expenses

Taxi rides after 10pm are reimbursed. Meals on business trips are capped at 60 SGD per day.
"""


def test_chunks_keep_their_section():
    chunks = chunk_text(HANDBOOK, size=120, overlap=0)
    sections = {sec for sec, _ in chunks}
    assert "Leave policy" in sections and "Expenses" in sections
    pdf = chunk_text("[page 1]\nIntro text.\n\n[page 2]\nThe price is 40 dollars.", size=40, overlap=0)
    assert ("page 2", "The price is 40 dollars.") in pdf


async def test_search_finds_the_right_passage():
    store = DocumentStore(FakeEmbedder())
    await store.add("handbook.md", HANDBOOK)
    await store.add("recipes.md", "# Pasta\n\nBoil water, add salt, cook spaghetti for 9 minutes.")
    hits = await store.search("how many days of annual leave do employees get", k=2)
    assert hits[0]["document"] == "handbook.md" and "18 days" in hits[0]["text"]
    assert hits[0]["section"] == "Leave policy"
    only = await store.search("leave", document_ids=[store.list()[-1]["documentId"]])
    assert {h["document"] for h in only} == {"handbook.md"}


async def test_vectors_are_deleted_after_90_days():
    store = DocumentStore(FakeEmbedder(), retention_days=90)
    old = await store.add("old.md", "Old notes about the 2026 roadmap.")
    new = await store.add("new.md", "New notes about the 2027 roadmap.")
    with SessionLocal() as db:
        db.execute(update(Document).where(Document.document_id == old["documentId"])
                   .values(created_at=utcnow() - timedelta(days=91)))
        db.execute(update(Document).where(Document.document_id == new["documentId"])
                   .values(created_at=utcnow() - timedelta(days=89)))
        db.commit()
    assert store.purge_expired() == 1
    assert [d["name"] for d in store.list()] == ["new.md"]
    with SessionLocal() as db:
        left = db.scalars(select(DocumentChunk.document_id).distinct()).all()
    assert left == [new["documentId"]]  # the old document's passages and vectors are gone too
    # Searching also purges, so an expired document is never returned.
    with SessionLocal() as db:
        db.execute(update(Document).values(created_at=utcnow() - timedelta(days=95)))
        db.commit()
    assert await store.search("roadmap") == []
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(DocumentChunk)) == 0


async def test_agent_answers_from_documents_and_cites_them():
    store = DocumentStore(FakeEmbedder())
    await store.add("handbook.md", HANDBOOK)
    llm = FakeLLM([tool_call("search_documents", query="taxi reimbursement"),
                   LLMResponse(text="Taxis after 10pm are reimbursed (handbook.md, Expenses).", input_tokens=300)])
    agent = make_agent(llm)
    agent.tools.extend(make_rag_tools(store, FileStore()))
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "Can I expense a late taxi?")
    assert "reimbursed" in result.reply
    assert result.sources[0]["kind"] == "doc" and result.sources[0]["title"].startswith("handbook.md — Expenses")
    assert "handbook.md — Expenses [your document]" in format_footer(result.sources, result.usage.to_dict())
    tool_msg = next(m for m in llm.calls[1]["messages"] if m["role"] == "tool")
    assert "Taxi rides after 10pm" in tool_msg["content"]


def test_zip_paths_are_checked():
    data = build_zip([{"path": "app/main.py", "content": "print('hi')"}, {"path": "README.md", "content": "# x"}])
    assert sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == ["README.md", "app/main.py"]
    # Leading slashes are dropped; parent directories and drive letters are refused.
    assert zipfile.ZipFile(io.BytesIO(build_zip([{"path": "/abs.py", "content": ""}]))).namelist() == ["abs.py"]
    for bad in ("../etc/passwd", "a/../../x", "C:/x.py"):
        try:
            build_zip([{"path": bad, "content": ""}])
        except ValueError:
            continue
        raise AssertionError(f"{bad} was accepted")


async def test_generated_code_comes_back_as_a_zip():
    files = [{"path": "todo/app.py", "content": "from fastapi import FastAPI\napp = FastAPI()\n"},
             {"path": "todo/requirements.txt", "content": "fastapi\n"}]
    zip_call = LLMResponse(text="", tool_calls=[ToolCall(id="c1", name="create_zip",
                                                         arguments={"name": "todo-api", "files": files})],
                           stop_reason="tool_use", input_tokens=200)
    llm = FakeLLM([zip_call,
                   LLMResponse(text="Here's a FastAPI starter: run `uvicorn app:app`.", input_tokens=300)])
    agent = make_agent(llm)
    store = FileStore()
    agent.tools.extend(make_rag_tools(DocumentStore(FakeEmbedder()), store))
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "Write me a FastAPI todo starter")
    assert [f["name"] for f in result.files] == ["todo-api.zip"]
    saved = store.get(result.files[0]["id"])
    assert sorted(zipfile.ZipFile(io.BytesIO(saved.data)).namelist()) == ["todo/app.py", "todo/requirements.txt"]
    # The download stays listed with the reply when the chat is reopened.
    assert agent.short_term.load(state.session_id).transcript[-1]["files"][0]["name"] == "todo-api.zip"


def test_upload_indexes_documents_and_they_can_be_listed_and_deleted(monkeypatch):
    monkeypatch.setattr(main, "make_llm", lambda s: FakeLLM())
    monkeypatch.setattr(settings, "app_access_key", "")
    monkeypatch.setattr(main, "OpenAIEmbedder", lambda *a, **k: FakeEmbedder())
    with TestClient(main.app) as c:
        up = c.post("/attachments", json={"name": "handbook.md", "mime": "text/markdown",
                                          "data": base64.b64encode(HANDBOOK.encode()).decode()}).json()
        assert up["documentId"]
        docs = c.get("/documents").json()
        assert docs["retentionDays"] == 90
        [doc] = docs["documents"]
        assert doc["name"] == "handbook.md" and doc["chunks"] >= 1
        assert doc["expiresAt"][:10] == (utcnow() + timedelta(days=90)).date().isoformat()
        # Uploading the same attachment's text again doesn't duplicate it; deleting removes it.
        assert c.delete(f"/documents/{doc['documentId']}").json() == {"deleted": True}
        assert c.get("/documents").json()["documents"] == []
        assert c.delete(f"/documents/{doc['documentId']}").status_code == 404


def test_generated_file_download_route(monkeypatch):
    monkeypatch.setattr(main, "make_llm", lambda s: FakeLLM())
    monkeypatch.setattr(settings, "app_access_key", "")
    with TestClient(main.app) as c:
        saved = c.app.state.agent.files.save("demo.zip", "application/zip",
                                             build_zip([{"path": "a.txt", "content": "A"}]))
        r = c.get(f"/files/{saved['id']}")
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        assert 'filename="demo.zip"' in r.headers["content-disposition"]
        assert zipfile.ZipFile(io.BytesIO(r.content)).read("a.txt") == b"A"
        assert c.get("/files/nope").status_code == 404
