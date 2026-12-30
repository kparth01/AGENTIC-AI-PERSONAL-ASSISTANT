from datetime import timedelta

import pytest

from app.config import Settings
from app.db import ScratchNote, SessionLocal, utcnow
from app.harness.agent import Agent
from app.harness.context import ContextManager
from app.harness.memory import LongTermMemory, ShortTermMemory, parse_extraction
from app.harness.model_registry import get_spec
from app.llm.anthropic_llm import to_anthropic_messages
from app.llm.base import LLMResponse, ToolCall
from app.llm.openai_llm import to_openai_messages
from app.tools.basic import make_basic_tools
from app.tools.memory_tools import make_memory_tools
from app.tools.registry import ToolRegistry
from app.tools.web import check_url
from conftest import FakeLLM, tool_call


def make_agent(llm, **overrides):
    settings = Settings()
    for k, v in overrides.items():
        setattr(settings, k, v)
    short, long = ShortTermMemory(), LongTermMemory()
    tools = ToolRegistry()
    tools.extend(make_basic_tools(settings.workspace_dir, settings.owner_timezone))
    tools.extend(make_memory_tools(long, short))
    return Agent(settings, llm, tools, short, long)


# ---- model-aware context ---------------------------------------------------------------
def test_budget_scales_with_model():
    small = ContextManager(get_spec("qwen3.5:4b"), ceiling=100_000).budget("sys", [])
    big = ContextManager(get_spec("claude-opus-5-5"), ceiling=100_000).budget("sys", [])
    huge = ContextManager(get_spec("claude-opus-5-5"), ceiling=800_000).budget("sys", [])
    assert small.total_input < 32_768  # bounded by the local model's window
    assert big.total_input == 90_000   # bounded by the cost ceiling
    assert huge.total_input > big.total_input
    assert small.tool_result_max < big.tool_result_max


def test_unknown_model_gets_conservative_default():
    spec = get_spec("some-new-model")
    assert spec.context_window == 32_768 and spec.name == "some-new-model"
    assert get_spec("claude-opus-5-5").context_window == 1_000_000
    assert get_spec("gpt-4o-mini").context_window == 128_000


async def test_fit_history_folds_old_turns_into_summary():
    cm = ContextManager(get_spec("llama3"), ceiling=100_000)  # 8k window
    budget = cm.budget("system", [])
    transcript = []
    for i in range(40):
        transcript += [{"role": "user", "content": f"question {i} " + "x" * 400},
                       {"role": "assistant", "content": f"answer {i} " + "y" * 400}]
    folded_seen = []

    async def summarize(old, folded, cap):
        folded_seen.extend(folded)
        return "summary of earlier turns"

    recent, summary, upto = await cm.fit_history(transcript, "", 0, budget, summarize)
    assert summary == "summary of earlier turns"
    assert upto == len(folded_seen) and upto % 2 == 0 and upto > 0
    assert recent == transcript[upto:]
    assert recent[0]["role"] == "user"
    assert cm.estimate_messages(recent) + cm.estimate(summary) <= budget.history


async def test_fit_history_leaves_short_chats_alone():
    cm = ContextManager(get_spec("claude-opus-5-5"), ceiling=100_000)
    transcript = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]

    async def summarize(*a):
        raise AssertionError("should not summarize")

    recent, summary, upto = await cm.fit_history(transcript, "", 0, cm.budget("s", []), summarize)
    assert recent == transcript and upto == 0


def test_clip_tool_result():
    cm = ContextManager(get_spec("llama3"), ceiling=100_000)
    budget = cm.budget("s", [])
    out = cm.clip_tool_result("z" * 100_000, budget)
    assert len(out) < 100_000 and "characters cut" in out


def test_calibration_moves_toward_actual():
    cm = ContextManager(get_spec("claude-opus-5-5"), ceiling=100_000)
    cm.observe(1000, 2000)
    assert cm.calibration > 1.0


# ---- memory ---------------------------------------------------------------------------
def test_long_term_memory_dedupes_and_searches():
    lt = LongTermMemory()
    a, created = lt.add("Parth prefers window seats on flights", "preference", 3)
    b, created2 = lt.add("parth prefers window seats on flights!", "preference", 5)
    assert created and not created2 and a == b
    lt.add("Parth's sister is called Riya", "person", 4)
    hits = lt.search("book me flights to Mumbai")
    assert hits and "window" in hits[0].content
    relevant = lt.relevant("anything", 10_000, lambda t: len(t) // 4)
    assert any("Riya" in m.content for m in relevant)  # importance >= 4 is always included
    assert lt.forget(a) and not lt.forget(a)


def test_scratchpad_is_temporary_and_per_session():
    st = ShortTermMemory(ttl_hours=1)
    st.note_write("s1", "flight", "SQ422")
    st.note_write("s1", "flight", "SQ424")  # overwrite
    assert st.notes("s1") == {"flight": "SQ424"}
    assert st.notes("s2") == {}
    with SessionLocal() as db:
        db.add(ScratchNote(session_id="s1", key="old", value="x", expires_at=utcnow() - timedelta(hours=1)))
        db.commit()
    assert "old" not in st.notes("s1")
    st.clear_working_context("s1")
    assert st.notes("s1") == {}


def test_parse_extraction_is_defensive():
    assert parse_extraction("nope") == []
    items = parse_extraction('Sure: {"memories": [{"content": "Likes tea", "category": "preference", '
                             '"importance": "4"}, {"bad": 1}]}')
    assert items == [{"content": "Likes tea", "category": "preference", "importance": 4}]


# ---- agent loop -----------------------------------------------------------------------
async def test_agent_runs_tools_and_saves_exchange():
    llm = FakeLLM([tool_call("calculate", expression="12*7"),
                   tool_call("remember", content="Parth's gym is at Tanjong Pagar", importance=4),
                   LLMResponse(text="12*7 is 84, and noted.", input_tokens=300)])
    agent = make_agent(llm)
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "what is 12*7? also remember my gym is at Tanjong Pagar")
    assert result.reply == "12*7 is 84, and noted."
    assert result.tools_used == ["calculate", "remember"]
    assert result.topic == "Test Chat Title"
    main_calls = [c for c in llm.calls if c["tools"]]
    tool_msgs = [m for m in main_calls[-1]["messages"] if m["role"] == "tool"]
    assert "12*7 = 84" in tool_msgs[0]["content"]
    assert "<context>" in main_calls[0]["messages"][-1]["content"]
    reloaded = ShortTermMemory().load(state.session_id)
    assert [m["role"] for m in reloaded.transcript] == ["user", "assistant"]
    assert "<context>" not in reloaded.transcript[0]["content"]  # only the raw message is stored
    assert any("Tanjong Pagar" in m.content for m in agent.long_term.all())

    # Next turn: the permanent memory is injected into the context.
    await agent.run_turn(state.session_id, "where do I work out?")
    last_user = [c for c in llm.calls if c["tools"]][-1]["messages"][-1]["content"]
    assert "Tanjong Pagar" in last_user


async def test_agent_stops_at_step_limit():
    llm = FakeLLM([tool_call("current_time") for _ in range(10)])
    agent = make_agent(llm, max_agent_steps=3)
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "loop forever please")
    assert "ran out of steps" in result.reply
    sent = [c for c in llm.calls if c["tools"]]
    assert len(sent) == 3
    assert "Harness note" in sent[-1]["messages"][-1]["content"]


async def test_failed_turn_is_not_saved():
    class Boom(FakeLLM):
        async def complete(self, **kw):
            if kw.get("tools"):
                raise RuntimeError("api down")
            return await super().complete(**kw)

    agent = make_agent(Boom())
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "hello there")
    assert "went wrong" in result.reply
    assert ShortTermMemory().load(state.session_id).transcript == []


async def test_unknown_tool_and_bad_args_go_back_to_model():
    llm = FakeLLM([tool_call("no_such_tool"), tool_call("calculate"), LLMResponse(text="done")])
    agent = make_agent(llm)
    state = agent.short_term.create_session()
    await agent.run_turn(state.session_id, "test the tools")
    tool_msgs = [m for m in [c for c in llm.calls if c["tools"]][-1]["messages"] if m["role"] == "tool"]
    assert tool_msgs[0]["is_error"] and "Unknown tool" in tool_msgs[0]["content"]
    assert tool_msgs[1]["is_error"] and "Missing required" in tool_msgs[1]["content"]


# ---- provider conversion --------------------------------------------------------------
def test_anthropic_groups_tool_results_in_one_user_message():
    calls = [ToolCall("t1", "a", {}), ToolCall("t2", "b", {})]
    msgs = to_anthropic_messages([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": calls, "raw": [{"type": "tool_use", "id": "t1"}]},
        {"role": "tool", "tool_call_id": "t1", "content": "r1"},
        {"role": "tool", "tool_call_id": "t2", "content": "r2", "images": ["AAAA"], "is_error": True},
    ])
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert msgs[1]["content"] == [{"type": "tool_use", "id": "t1"}]  # raw blocks replayed as-is
    results = msgs[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert results[1]["is_error"] and results[1]["content"][1]["type"] == "image"


def test_openai_conversion_moves_images_to_user_turn():
    msgs = to_openai_messages("sys", [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [ToolCall("c1", "shot", {"x": 1})]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok", "images": ["AAAA"]},
    ])
    assert msgs[0]["role"] == "system"
    assert msgs[2]["tool_calls"][0]["function"]["arguments"] == '{"x": 1}'
    assert msgs[3]["role"] == "tool" and msgs[4]["role"] == "user"


# ---- tools ----------------------------------------------------------------------------
@pytest.mark.parametrize("url", ["http://localhost:8000", "http://postgres.railway.internal:5432",
                                 "http://127.0.0.1/", "file:///etc/passwd", "http://10.0.0.5/admin"])
def test_check_url_blocks_private_targets(url):
    with pytest.raises(ValueError):
        check_url(url)


async def test_file_tools_stay_in_workspace(tmp_path):
    reg = ToolRegistry()
    reg.extend(make_basic_tools(str(tmp_path), "Asia/Singapore"))
    from app.tools.registry import ToolContext

    ctx = ToolContext("s", "web")
    assert not (await reg.run("write_file", {"path": "notes/a.txt", "content": "hi"}, ctx)).is_error
    assert (await reg.run("read_file", {"path": "notes/a.txt"}, ctx)).text == "hi"
    escaped = await reg.run("read_file", {"path": "../../etc/passwd"}, ctx)
    assert escaped.is_error and "workspace" in escaped.text
    calc = await reg.run("calculate", {"expression": "__import__('os')"}, ctx)
    assert calc.is_error


async def test_missing_api_key_is_reported_not_crashing(monkeypatch):
    from app.llm.openai_llm import OpenAILLM

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    llm = OpenAILLM()  # must not raise at startup
    agent = make_agent(llm)
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "hello")
    assert "OPENAI_API_KEY is not set" in result.reply


async def test_retired_model_is_reported_clearly(monkeypatch):
    import httpx
    import openai
    from app.llm.openai_llm import OpenAILLM

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    llm = OpenAILLM()

    async def gone(**kwargs):
        request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        raise openai.NotFoundError("retired", response=httpx.Response(404, request=request), body=None)

    monkeypatch.setattr(llm.client.chat.completions, "create", gone)
    agent = make_agent(llm)
    state = agent.short_term.create_session()
    result = await agent.run_turn(state.session_id, "hello")
    assert "isn't available on this OpenAI account" in result.reply
