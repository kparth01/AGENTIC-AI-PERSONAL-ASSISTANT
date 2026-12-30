import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="assistant-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["WORKSPACE_DIR"] = f"{_tmp}/workspace"
os.environ["BROWSER_ENABLED"] = "false"
os.environ["MEMORY_AUTO_EXTRACT"] = "false"
os.environ.pop("TELEGRAM_BOT_TOKEN", None)
os.environ.pop("APP_ACCESS_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.llm.base import LLMClient, LLMResponse, ToolCall  # noqa: E402


class FakeLLM(LLMClient):
    """Replays scripted responses and records every request."""

    provider = "fake"

    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = []

    async def complete(self, *, model, system, messages, tools=None, max_tokens=4096):
        self.calls.append({"model": model, "system": system, "messages": [dict(m) for m in messages],
                           "tools": tools})
        if tools is None:  # housekeeping call (title, summary, extraction)
            prompt = messages[-1]["content"]
            if "title" in prompt:
                return LLMResponse(text="Test Chat Title")
            if "summary" in prompt:
                return LLMResponse(text="SUMMARY: earlier talk")
            return LLMResponse(text='{"memories": []}')
        if self.script:
            return self.script.pop(0)
        return LLMResponse(text="ok", input_tokens=100)


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture
def fake_llm():
    return FakeLLM()


def tool_call(name, **args):
    return LLMResponse(text="", tool_calls=[ToolCall(id=f"call_{name}", name=name, arguments=args)],
                       stop_reason="tool_use", input_tokens=200)
