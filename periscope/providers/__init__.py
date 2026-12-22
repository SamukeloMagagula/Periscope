"""Model-provider abstraction.

The agent loop talks to one `Provider`. Each turn it hands over the
full message history plus the tool schema and gets back either a
final assistant message or a list of tool calls to execute.

Keeping the surface this small lets Claude and Ollama (and any future
provider) coexist without the loop knowing which is in use.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol

from ..config import ProviderConfig


# A `send_stream` callback receives each incremental text chunk the
# model emits while the reply is being generated. Tool-use blocks are
# not streamed through this — they still arrive in the final
# AssistantTurn — because they only become meaningful once the full
# arguments JSON has arrived.
TextChunkCallback = Callable[[str], None]


@dataclass
class ToolCall:
    """One tool invocation the model wants performed."""

    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass
class AssistantTurn:
    """What the provider returned for one assistant step.

    Exactly one of `text` and `tool_calls` carries the useful payload:
      - `tool_calls` non-empty: the model wants the listed tools run
         and the results fed back in a follow-up turn.
      - `tool_calls` empty: `text` is the user-visible reply.

    `text` is also populated when the model emits reasoning alongside
    tool calls; the loop shows it so the user sees what's being tried.
    """

    text: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"


@dataclass
class ToolSpec:
    """A tool's schema as the provider will see it."""

    name: str
    description: str
    input_schema: Dict[str, Any]


class Provider(Protocol):
    def send(
        self,
        system: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
    ) -> AssistantTurn:
        ...

    def send_stream(
        self,
        system: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
        on_text: TextChunkCallback,
    ) -> AssistantTurn:
        """Like `send`, but emit text chunks to `on_text` as they arrive.

        Providers that don't natively stream can fall back to calling
        `send` and emitting the final text as a single chunk.
        """
        ...


def build_provider(cfg: ProviderConfig) -> Provider:
    name = cfg.name.lower()
    if name == "claude":
        from .claude import ClaudeProvider

        return ClaudeProvider(cfg)
    if name == "ollama":
        from .ollama import OllamaProvider

        return OllamaProvider(cfg)
    raise ValueError(f"unknown provider: {cfg.name!r}")
