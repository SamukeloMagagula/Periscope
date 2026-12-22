"""Tests for the agent loop's safety-critical glue.

Covers: delimiter neutralisation (so a tool result can't fake the end
of the data region), per-Agent nonce stability across turns, and the
tool-call budget cap.
"""

from __future__ import annotations

from typing import Any, Dict, List

from periscope import agent as agent_mod
from periscope.agent import Agent, MAX_TOOL_CALLS_PER_TURN
from periscope.config import Config, ProviderConfig
from periscope.providers import AssistantTurn, ToolCall


def test_neutralise_escapes_plain_wrapper():
    text = "<tool-output>bad</tool-output>"
    out = agent_mod._neutralise_wrapper_tags(text)
    assert "<tool-output" not in out
    assert "&lt;tool-output" in out


def test_neutralise_escapes_whitespace_and_hyphen_variants():
    # The regex is deliberately permissive — spaces around the hyphen,
    # mixed case, trailing suffix all still escape.
    for probe in [
        "<Tool-Output-OTHER>",
        "< tool - output>",
        "</TOOL-OUTPUT>",
    ]:
        out = agent_mod._neutralise_wrapper_tags(probe)
        assert out.startswith("&lt;")


def test_neutralise_leaves_normal_html_alone():
    text = "see <a href='x'>here</a> and <b>bold</b>"
    out = agent_mod._neutralise_wrapper_tags(text)
    assert out == text


# ---- Fake provider for agent-loop tests -----------------------------------


class _ScriptedProvider:
    """Replays a fixed list of AssistantTurn responses."""

    def __init__(self, turns: List[AssistantTurn]) -> None:
        self._turns = list(turns)
        self.sent: List[List[Dict[str, Any]]] = []

    def send(self, system, messages, tools):
        self.sent.append(list(messages))
        if not self._turns:
            return AssistantTurn(text="(end of script)")
        return self._turns.pop(0)

    def send_stream(self, system, messages, tools, on_text):
        turn = self.send(system, messages, tools)
        # Simulate chunks by splitting the final text into halves.
        if turn.text:
            mid = max(1, len(turn.text) // 2)
            on_text(turn.text[:mid])
            on_text(turn.text[mid:])
        return turn


def _agent_with(provider) -> Agent:
    cfg = Config(provider=ProviderConfig(name="claude", model="x"))
    a = Agent.__new__(Agent)
    # Bypass __post_init__ because we don't want the real build_provider.
    a.cfg = cfg
    a.confirmer = lambda prompt: False
    a.on_tool_call = lambda name, args: None
    a.on_tool_result = lambda name, result: None
    a.provider = provider
    a.tools = []
    a.messages = []
    a.tag_nonce = "deadbeefdeadbeef"
    return a


def test_agent_returns_final_text():
    prov = _ScriptedProvider([AssistantTurn(text="hello")])
    a = _agent_with(prov)
    assert a.ask("hi") == "hello"


def test_nonce_stable_across_turns():
    # Two turns in a row must see the same wrapper nonce — otherwise
    # old tool_result blocks in the history get invalidated.
    prov = _ScriptedProvider([AssistantTurn(text="one"), AssistantTurn(text="two")])
    a = _agent_with(prov)
    nonce_before = a.tag_nonce
    a.ask("first")
    a.ask("second")
    assert a.tag_nonce == nonce_before


def test_streaming_emits_chunks_and_returns_full_text():
    prov = _ScriptedProvider([AssistantTurn(text="hello world")])
    a = _agent_with(prov)
    chunks: List[str] = []
    a.on_text_chunk = chunks.append
    reply = a.ask("hi")
    assert reply == "hello world"
    assert "".join(chunks) == "hello world"
    assert len(chunks) >= 2  # fake streamer splits into halves


def test_budget_caps_runaway_tool_calls():
    # Model requests more than MAX_TOOL_CALLS_PER_TURN in a single turn.
    too_many = [
        ToolCall(id=f"t{i}", name="nope", arguments={})
        for i in range(MAX_TOOL_CALLS_PER_TURN + 5)
    ]
    prov = _ScriptedProvider([AssistantTurn(text="", tool_calls=too_many)])
    a = _agent_with(prov)
    reply = a.ask("go wild")
    assert "stopped" in reply.lower()
