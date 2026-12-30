"""Projects, UI settings and file attachments: the web app's own data next to the chats."""
from __future__ import annotations

import base64
import mimetypes
import uuid

from sqlalchemy import delete, select

from .db import AppSetting, Attachment, Project, SessionLocal

# ---- projects ----------------------------------------------------------------------


def _project_dict(p: Project) -> dict:
    return {"projectId": p.project_id, "name": p.name, "instructions": p.instructions or "",
            "createdAt": p.created_at.isoformat() + "Z" if p.created_at else None}


class Projects:
    def list(self) -> list[dict]:
        with SessionLocal() as db:
            return [_project_dict(p) for p in db.scalars(select(Project).order_by(Project.updated_at.desc())).all()]

    def get(self, project_id: str | None) -> dict | None:
        if not project_id:
            return None
        with SessionLocal() as db:
            p = db.scalar(select(Project).where(Project.project_id == project_id))
            return _project_dict(p) if p else None

    def create(self, name: str, instructions: str = "") -> dict:
        p = Project(project_id=str(uuid.uuid4()), name=name.strip()[:255] or "Untitled project",
                    instructions=instructions.strip())
        with SessionLocal() as db:
            db.add(p)
            db.commit()
            return _project_dict(p)

    def update(self, project_id: str, name: str | None = None, instructions: str | None = None) -> dict | None:
        with SessionLocal() as db:
            p = db.scalar(select(Project).where(Project.project_id == project_id))
            if p is None:
                return None
            if name is not None and name.strip():
                p.name = name.strip()[:255]
            if instructions is not None:
                p.instructions = instructions.strip()
            db.commit()
            return _project_dict(p)

    def delete(self, project_id: str) -> bool:
        with SessionLocal() as db:
            gone = db.execute(delete(Project).where(Project.project_id == project_id)).rowcount
            db.commit()
        return bool(gone)


# ---- settings ----------------------------------------------------------------------

SETTING_KEYS = ("owner_name", "custom_instructions", "default_model")


class UISettings:
    """Values set in the web UI win over the environment defaults."""

    def __init__(self, defaults: dict[str, str]):
        self.defaults = defaults

    def all(self) -> dict[str, str]:
        with SessionLocal() as db:
            stored = {s.key: s.value for s in db.scalars(select(AppSetting)).all()}
        return {k: stored.get(k) or self.defaults.get(k, "") for k in SETTING_KEYS}

    def get(self, key: str) -> str:
        return self.all().get(key, "")

    def update(self, values: dict[str, str | None]) -> dict[str, str]:
        with SessionLocal() as db:
            for key, value in values.items():
                if key not in SETTING_KEYS or value is None:
                    continue
                row = db.get(AppSetting, key)
                if row is None:
                    db.add(AppSetting(key=key, value=value.strip()))
                else:
                    row.value = value.strip()
            db.commit()
        return self.all()


# ---- attachments -------------------------------------------------------------------

IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".html", ".htm", ".log", ".ini", ".toml",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".go", ".rs", ".rb", ".php", ".c", ".h", ".cpp", ".cs",
    ".sql", ".sh", ".css", ".scss", ".swift", ".dart", ".env.example",
}
MAX_TEXT_CHARS = 400_000


class AttachmentError(ValueError):
    pass


def extract(name: str, mime: str, data: bytes) -> tuple[str, str, str]:
    """Return (kind, text, mime) for an upload, or raise AttachmentError if it can't be read."""
    mime = (mime or mimetypes.guess_type(name)[0] or "application/octet-stream").lower()
    lower = name.lower()
    if mime in IMAGE_TYPES:
        return "image", "", mime
    if mime == "application/pdf" or lower.endswith(".pdf"):
        from .tools.web import pdf_to_text
        try:
            _, text, pages = pdf_to_text(data)
        except Exception as exc:  # noqa: BLE001 - pypdf raises many types
            raise AttachmentError(f"Couldn't read that PDF ({exc.__class__.__name__}).") from exc
        if not text.strip():
            raise AttachmentError("That PDF has no text layer (it may be a scan).")
        return "text", text[:MAX_TEXT_CHARS], "application/pdf"
    if mime.startswith("text/") or any(lower.endswith(ext) for ext in TEXT_EXTENSIONS) or mime in {
            "application/json", "application/xml", "application/x-yaml"}:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        return "text", text[:MAX_TEXT_CHARS], mime
    raise AttachmentError("I can read text, code, PDF and image files (PNG, JPEG, GIF, WebP).")


class Attachments:
    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes

    def add(self, name: str, mime: str, data: bytes) -> dict:
        if len(data) > self.max_bytes:
            raise AttachmentError(f"Files can be up to {self.max_bytes // (1024 * 1024)} MB.")
        if not data:
            raise AttachmentError("That file is empty.")
        kind, text, mime = extract(name, mime, data)
        att = Attachment(attachment_id=str(uuid.uuid4()), name=name[:255] or "file", mime=mime, kind=kind,
                         size=len(data), text=text,
                         data=base64.b64encode(data).decode() if kind == "image" else "")
        with SessionLocal() as db:
            db.add(att)
            db.commit()
        return self.describe(att)

    @staticmethod
    def describe(att: Attachment) -> dict:
        return {"id": att.attachment_id, "name": att.name, "kind": att.kind, "mime": att.mime, "size": att.size,
                "chars": len(att.text or "")}

    def get_many(self, ids: list[str]) -> list[Attachment]:
        if not ids:
            return []
        with SessionLocal() as db:
            found = {a.attachment_id: a for a in
                     db.scalars(select(Attachment).where(Attachment.attachment_id.in_(ids))).all()}
        return [found[i] for i in ids if i in found]
