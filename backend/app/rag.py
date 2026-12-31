"""Retrieval over the owner's documents, and downloadable files the assistant makes.

Documents are split into passages, each passage is embedded (OpenAI text-embedding-3-small by default) and
stored in the app's own database: no vector service to pay for. Search is cosine similarity in numpy over the
stored vectors, which is plenty for one person's files. Documents, passages and vectors are deleted
RAG_RETENTION_DAYS (90) after they were added.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import posixpath
import re
import uuid
import zipfile
from datetime import timedelta
from typing import Protocol

import numpy as np
from sqlalchemy import delete, select

from .db import Document, DocumentChunk, GeneratedFile, SessionLocal, utcnow

logger = logging.getLogger(__name__)

CHUNK_CHARS = 1500
CHUNK_OVERLAP = 200
EMBED_BATCH = 96
MAX_DOC_CHUNKS = 2000  # about 3 MB of text


class RagError(Exception):
    """Shown to the owner as is (e.g. no embedding key)."""


# ---- chunking -----------------------------------------------------------------------

_PAGE = re.compile(r"^\[page (\d+)\]")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[tuple[str, str]]:
    """Split text into (section, passage) pairs of about `size` characters.

    The section names where a passage is: the last Markdown heading seen and, for PDFs, the page
    ("Pricing · page 4"), so answers can cite it. A new heading or page starts a new passage.
    """
    heading, page = "", ""
    out: list[tuple[str, str]] = []
    tail = ""        # end of the previous passage, carried over for context
    parts: list[str] = []
    section = ""

    def flush() -> None:
        nonlocal parts, tail
        if parts:
            body = "\n".join(([tail] if tail else []) + parts).strip()
            out.append((section[:255], body))
            tail = body[-overlap:] if overlap else ""
        parts = []

    def label() -> str:
        return " · ".join(p for p in (heading, f"page {page}" if page else "") if p)

    for raw in re.split(r"\n\s*\n", text):
        para = raw.strip()
        if not para:
            continue
        first = para.splitlines()[0]
        if m := _PAGE.match(first):
            flush()
            tail = ""
            page = m.group(1)
            para = para[m.end():].strip()
        elif m := _HEADING.match(first):
            flush()
            tail = ""
            heading = m.group(2)[:120]
        if not parts:
            section = label()
        if not para:
            continue
        while len(para) > size:  # very long paragraphs (tables, minified text) are cut hard
            if parts:
                flush()
                section = label()
            parts.append(para[:size])
            flush()
            section = label()
            para = para[size:]
        if parts and sum(len(p) for p in parts) + len(para) > size:
            flush()
            section = label()
        parts.append(para)
    flush()
    return out


# ---- embeddings ---------------------------------------------------------------------


class Embedder(Protocol):
    model: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class OpenAIEmbedder:
    """OpenAI embeddings; uses the OPENAI_API_KEY the chat model already uses."""

    def __init__(self, model: str = "text-embedding-3-small", dimensions: int = 512):
        self.model, self.dimensions = model, dimensions
        self._client = None

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not os.getenv("OPENAI_API_KEY"):
            raise RagError("Documents can't be indexed: OPENAI_API_KEY is not set on the server "
                           "(it's used for embeddings).")
        import openai
        from openai import AsyncOpenAI

        if self._client is None:
            self._client = AsyncOpenAI()
        vectors: list[list[float]] = []
        for i in range(0, len(texts), EMBED_BATCH):
            batch = [t[:8000] for t in texts[i:i + EMBED_BATCH]]
            kwargs = {"dimensions": self.dimensions} if self.model.startswith("text-embedding-3") else {}
            try:
                resp = await self._client.embeddings.create(model=self.model, input=batch, **kwargs)
            except openai.AuthenticationError as exc:
                raise RagError("OpenAI rejected the API key used for embeddings.") from exc
            except openai.NotFoundError as exc:
                raise RagError(f"The embedding model {self.model} isn't available on this OpenAI account.") from exc
            vectors.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
        return vectors


def _pack(vec) -> bytes:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    return (arr / norm if norm else arr).tobytes()


# ---- documents ----------------------------------------------------------------------


def _doc_dict(d: Document, retention_days: int) -> dict:
    expires = d.created_at + timedelta(days=retention_days) if d.created_at else None
    return {"documentId": d.document_id, "name": d.name, "chunks": d.chunk_count, "chars": d.chars,
            "attachmentId": d.attachment_id,
            "createdAt": d.created_at.isoformat() + "Z" if d.created_at else None,
            "expiresAt": expires.isoformat() + "Z" if expires else None}


class DocumentStore:
    def __init__(self, embedder: Embedder, retention_days: int = 90):
        self.embedder, self.retention_days = embedder, retention_days

    async def add(self, name: str, text: str, attachment_id: str | None = None) -> dict:
        """Chunk, embed and store a document. Re-adding the same attachment returns the existing one."""
        if attachment_id:
            with SessionLocal() as db:
                existing = db.scalar(select(Document).where(Document.attachment_id == attachment_id))
                if existing:
                    return _doc_dict(existing, self.retention_days)
        chunks = chunk_text(text)[:MAX_DOC_CHUNKS]
        if not chunks:
            raise RagError("That file has no text to index.")
        vectors = await self.embedder.embed([f"{name} · {sec}\n{body}" if sec else f"{name}\n{body}"
                                             for sec, body in chunks])
        doc = Document(document_id=str(uuid.uuid4()), name=name[:255], attachment_id=attachment_id,
                       chunk_count=len(chunks), chars=len(text), embedding_model=self.embedder.model)
        with SessionLocal() as db:
            db.add(doc)
            db.flush()
            db.add_all(DocumentChunk(document_id=doc.document_id, ordinal=i, section=sec, text=body,
                                     embedding=_pack(vec))
                       for i, ((sec, body), vec) in enumerate(zip(chunks, vectors)))
            db.commit()
        logger.info("Indexed %s: %s chunks", name, len(chunks))
        return _doc_dict(doc, self.retention_days)

    def list(self) -> list[dict]:
        with SessionLocal() as db:
            docs = db.scalars(select(Document).order_by(Document.created_at.desc())).all()
            return [_doc_dict(d, self.retention_days) for d in docs]

    def delete(self, document_id: str) -> bool:
        with SessionLocal() as db:
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
            gone = db.execute(delete(Document).where(Document.document_id == document_id)).rowcount
            db.commit()
        return bool(gone)

    def purge_expired(self, now=None) -> int:
        """Delete documents (with their passages and vectors) older than the retention period."""
        cutoff = (now or utcnow()) - timedelta(days=self.retention_days)
        with SessionLocal() as db:
            ids = list(db.scalars(select(Document.document_id).where(Document.created_at < cutoff)).all())
            if ids:
                db.execute(delete(DocumentChunk).where(DocumentChunk.document_id.in_(ids)))
                db.execute(delete(Document).where(Document.document_id.in_(ids)))
                db.commit()
        if ids:
            logger.info("Purged %s document(s) older than %s days", len(ids), self.retention_days)
        return len(ids)

    async def search(self, query: str, k: int = 6, document_ids: list[str] | None = None) -> list[dict]:
        self.purge_expired()
        with SessionLocal() as db:
            q = select(DocumentChunk, Document.name).join(Document,
                                                          Document.document_id == DocumentChunk.document_id)
            if document_ids:
                q = q.where(DocumentChunk.document_id.in_(document_ids))
            rows = db.execute(q).all()
        if not rows:
            return []
        qvec = np.frombuffer(_pack((await self.embedder.embed([query]))[0]), dtype=np.float32)
        dims = qvec.shape[0]
        rows = [(c, n) for c, n in rows if len(c.embedding) == dims * 4]  # skip vectors from another model
        if not rows:
            return []
        matrix = np.vstack([np.frombuffer(c.embedding, dtype=np.float32) for c, _ in rows])
        scores = matrix @ qvec
        best = np.argsort(-scores)[:k]
        return [{"documentId": rows[i][0].document_id, "document": rows[i][1], "section": rows[i][0].section,
                 "text": rows[i][0].text, "score": round(float(scores[i]), 3)} for i in best]


async def purge_daily(store: DocumentStore) -> None:
    """Background task: purge once a day (the service may sleep; startup and every search purge too)."""
    while True:
        try:
            store.purge_expired()
        except Exception:  # noqa: BLE001 - keep the loop alive
            logger.exception("Document purge failed")
        await asyncio.sleep(24 * 3600)


# ---- generated files ----------------------------------------------------------------

MAX_ZIP_FILES = 300
MAX_ZIP_BYTES = 10 * 1024 * 1024


class FileError(ValueError):
    pass


def _safe_path(path: str) -> str:
    clean = posixpath.normpath(path.replace("\\", "/").strip().lstrip("/"))
    if not clean or clean == "." or clean.startswith("..") or ":" in clean.split("/")[0]:
        raise FileError(f"Bad file path: {path!r}. Use relative paths like src/app.py.")
    return clean


def build_zip(files: list[dict]) -> bytes:
    if not files:
        raise FileError("No files to zip.")
    if len(files) > MAX_ZIP_FILES:
        raise FileError(f"Too many files ({len(files)}); the limit is {MAX_ZIP_FILES}.")
    buf = io.BytesIO()
    seen = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            path = _safe_path(str(f.get("path", "")))
            if path in seen:
                raise FileError(f"The path {path} appears twice.")
            seen.add(path)
            zf.writestr(path, str(f.get("content", "")))
    data = buf.getvalue()
    if len(data) > MAX_ZIP_BYTES:
        raise FileError("The zip is larger than 10 MB.")
    return data


class FileStore:
    def save(self, name: str, mime: str, data: bytes, session_id: str | None = None) -> dict:
        f = GeneratedFile(file_id=str(uuid.uuid4()), session_id=session_id, name=name[:255], mime=mime,
                          size=len(data), data=data)
        with SessionLocal() as db:
            db.add(f)
            db.commit()
        return {"id": f.file_id, "name": f.name, "mime": f.mime, "size": f.size}

    def get(self, file_id: str) -> GeneratedFile | None:
        with SessionLocal() as db:
            return db.scalar(select(GeneratedFile).where(GeneratedFile.file_id == file_id))
