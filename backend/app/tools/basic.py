"""Calculator, clock, and file tools (files are confined to WORKSPACE_DIR)."""
from __future__ import annotations

import ast
import operator
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .registry import Tool, ToolContext, schema

_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("only numbers and + - * / // % ** ( ) are allowed")


def calculate(ctx: ToolContext, expression: str) -> str:
    result = _eval(ast.parse(expression, mode="eval"))
    return f"{expression} = {result}"


def make_basic_tools(workspace_dir: str, timezone: str) -> list[Tool]:
    root = Path(workspace_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    def resolve(path: str) -> Path:
        target = (root / path.lstrip("/")).resolve()
        if target != root and root not in target.parents:
            raise ValueError("path must stay inside the assistant's workspace")
        return target

    def current_time(ctx: ToolContext, timezone_name: str = "") -> str:
        tz = ZoneInfo(timezone_name or timezone)
        return datetime.now(tz).strftime(f"%A %d %B %Y, %H:%M ({tz.key})")

    def write_file(ctx: ToolContext, path: str, content: str, append: bool = False) -> str:
        target = resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a" if append else "w", encoding="utf-8") as f:
            f.write(content)
        return f"{'Appended to' if append else 'Wrote'} {target.relative_to(root)} ({len(content)} chars)"

    def read_file(ctx: ToolContext, path: str) -> str:
        return resolve(path).read_text(encoding="utf-8", errors="replace")

    def list_files(ctx: ToolContext, path: str = "") -> str:
        target = resolve(path or ".")
        entries = sorted(os.listdir(target))
        return "\n".join(entries) if entries else "(empty)"

    def delete_file(ctx: ToolContext, path: str) -> str:
        target = resolve(path)
        if not target.is_file():
            return f"No file at {path}"
        target.unlink()
        return f"Deleted {path}"

    return [
        Tool("calculate", "Evaluate an arithmetic expression exactly, e.g. '(1250*1.08)/12'. Use it for any maths.",
             schema({"expression": {"type": "string"}}, ["expression"]), calculate),
        Tool("current_time", f"Current date and time. Defaults to the owner's timezone ({timezone}).",
             schema({"timezone_name": {"type": "string", "description": "IANA name, e.g. Europe/London"}}),
             current_time),
        Tool("write_file", "Create or overwrite a text file in the assistant's workspace (set append=true to add).",
             schema({"path": {"type": "string"}, "content": {"type": "string"}, "append": {"type": "boolean"}},
                    ["path", "content"]), write_file),
        Tool("read_file", "Read a text file from the assistant's workspace.",
             schema({"path": {"type": "string"}}, ["path"]), read_file),
        Tool("list_files", "List files in the assistant's workspace.",
             schema({"path": {"type": "string"}}), list_files),
        Tool("delete_file", "Delete a file from the assistant's workspace. Only when the owner asks.",
             schema({"path": {"type": "string"}}, ["path"]), delete_file),
    ]
