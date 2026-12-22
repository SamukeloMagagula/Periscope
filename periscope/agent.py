"""The agent loop.

Keeps a Claude-shaped message history and drives the provider:

  1. Append user text as a message.
  2. Call provider.send(system, messages, tools).
  3. If the response has tool_use blocks, run each (via the registered
     Tool.run), append a user turn whose content is the tool_result
     blocks, and loop.
  4. Otherwise, hand the text back to the caller.

A hard cap on tool rounds per user turn prevents a loop a confused
model could otherwise get stuck in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List

from .config import Config
from .providers import AssistantTurn, Provider, build_provider
from .tools import Confirmer, Tool, build_registry


MAX_TOOL_ROUNDS = 20


@dataclass
class Agent:
    cfg: Config
    confirmer: Confirmer
    on_tool_call: Callable[[str, Dict[str, Any]], None] = lambda name, args: None
    on_tool_result: Callable[[str, str], None] = lambda name, result: None
    provider: Provider = field(init=False)
    tools: List[Tool] = field(init=False)
    messages: List[Dict[str, Any]] = field(init=False, default_factory=list)

    def __post_init__(self) -> None:
        self.provider = build_provider(self.cfg.provider)
        self.tools = build_registry(self.cfg)

    def _tool_by_name(self, name: str) -> Tool:
        for t in self.tools:
            if t.name == name:
                return t
        raise KeyError(name)

    def ask(self, user_text: str) -> str:
        self.messages.append({"role": "user", "content": user_text})
        specs = [t.to_spec() for t in self.tools]

        for _ in range(MAX_TOOL_ROUNDS):
            turn: AssistantTurn = self.provider.send(
                self.cfg.system_prompt, self.messages, specs
            )

            # Record what the model said so the next turn sees it.
            assistant_blocks: List[Dict[str, Any]] = []
            if turn.text:
                assistant_blocks.append({"type": "text", "text": turn.text})
            for call in turn.tool_calls:
                assistant_blocks.append(
                    {
                        "type": "tool_use",
                        "id": call.id,
                        "name": call.name,
                        "input": call.arguments,
                    }
                )
            self.messages.append({"role": "assistant", "content": assistant_blocks})

            if not turn.tool_calls:
                return turn.text

            # Run each requested tool and feed results back.
            result_blocks: List[Dict[str, Any]] = []
            for call in turn.tool_calls:
                self.on_tool_call(call.name, call.arguments)
                try:
                    tool = self._tool_by_name(call.name)
                    output = tool.run(call.arguments, self.cfg, self.confirmer)
                except KeyError:
                    output = f"ERROR: no such tool {call.name!r}"
                except Exception as err:  # noqa: BLE001
                    output = f"ERROR: tool {call.name!r} raised: {err}"
                self.on_tool_result(call.name, output)
                result_blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "content": output,
                    }
                )
            self.messages.append({"role": "user", "content": result_blocks})

        return (
            "(Periscope hit the per-turn tool-round cap "
            f"({MAX_TOOL_ROUNDS}) without the model settling on a reply. "
            "Try a simpler ask.)"
        )
