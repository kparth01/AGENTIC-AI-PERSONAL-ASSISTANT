"""search_documents / list_documents over the owner's indexed files, and create_zip for generated code."""
from __future__ import annotations

from ..rag import DocumentStore, FileError, FileStore, RagError, build_zip
from .registry import Tool, ToolContext, ToolOutput, schema


def make_rag_tools(store: DocumentStore, files: FileStore) -> list[Tool]:
    async def search_documents(ctx: ToolContext, query: str, document: str = "", count: int = 6) -> ToolOutput:
        ids = None
        if document:
            wanted = document.lower()
            ids = [d["documentId"] for d in store.list()
                   if d["documentId"] == document or wanted in d["name"].lower()]
            if not ids:
                return ToolOutput(f"No indexed document matches {document!r}. Call list_documents.", is_error=True)
        try:
            hits = await store.search(query, k=max(1, min(int(count or 6), 12)), document_ids=ids)
        except RagError as exc:
            return ToolOutput(str(exc), is_error=True)
        if not hits:
            return ToolOutput("No indexed documents to search (or none match). Files the owner uploads in the "
                              "web app are indexed for 90 days.", is_error=True)
        parts = []
        for i, h in enumerate(hits, 1):
            where = f"{h['document']} — {h['section']}" if h["section"] else h["document"]
            ctx.sources.append({"kind": "doc", "url": f"doc://{h['documentId']}#{h['section']}",
                                "title": where[:200]})
            parts.append(f"[{i}] {where} (relevance {h['score']})\n{h['text']}")
        return ToolOutput("\n\n".join(parts) + "\n\nCite the document and section you used, e.g. "
                          "(budget.pdf, page 3).")

    def list_documents(ctx: ToolContext) -> str:
        docs = store.list()
        if not docs:
            return "No documents are indexed yet."
        return "\n".join(f"- {d['name']} ({d['chunks']} passages, added {d['createdAt'][:10]}, "
                         f"deleted after {d['expiresAt'][:10]}) id={d['documentId']}" for d in docs)

    def create_zip(ctx: ToolContext, name: str, files: list) -> ToolOutput:
        try:
            data = build_zip(files if isinstance(files, list) else [])
        except FileError as exc:
            return ToolOutput(str(exc), is_error=True)
        filename = name.strip().removesuffix(".zip")[:100] or "code"
        saved = files_store_save(f"{filename}.zip", data, ctx.session_id)
        ctx.files.append(saved)
        listing = ", ".join(str(f.get("path")) for f in files[:20]) + (" ..." if len(files) > 20 else "")
        return ToolOutput(f"Created {saved['name']} ({saved['size']} bytes, {len(files)} files: {listing}). "
                          "It is shown to the owner as a download under your reply; don't paste the files "
                          "again, just summarise what's inside and how to run it.")

    def files_store_save(filename: str, data: bytes, session_id: str) -> dict:
        return files.save(filename, "application/zip", data, session_id)

    return [
        Tool("search_documents",
             "Search the owner's uploaded documents (PDFs, notes, code, CSVs indexed for retrieval) and get "
             "the most relevant passages with their document name and section. Use it whenever the owner "
             "asks about their files or documents, even ones uploaded in earlier chats. Optionally limit to "
             "one document by name or id.",
             schema({"query": {"type": "string", "description": "What to look for, in natural language."},
                     "document": {"type": "string", "description": "Optional document name (or part) or id."},
                     "count": {"type": "integer", "description": "Passages to return (1-12, default 6)."}},
                    ["query"]),
             search_documents),
        Tool("list_documents", "List the owner's indexed documents with the date each is deleted (90 days "
                               "after it was added).", schema(), list_documents),
        Tool("create_zip",
             "Package generated code or other text files into a .zip the owner downloads from the chat. Use it "
             "when the owner asks for code that spans more than one file, a project, or a download. Give every "
             "file's relative path and full content.",
             schema({"name": {"type": "string", "description": "Zip file name without extension, e.g. todo-api."},
                     "files": {"type": "array", "description": "Files to include.",
                               "items": {"type": "object",
                                         "properties": {"path": {"type": "string",
                                                                 "description": "Relative path, e.g. src/main.py"},
                                                        "content": {"type": "string"}},
                                         "required": ["path", "content"]}}},
                    ["name", "files"]),
             create_zip),
    ]
