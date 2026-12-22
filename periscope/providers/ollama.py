"""Ollama provider.

Uses the Ollama `/api/chat` HTTP endpoint with its tool-use shape.
See https://github.com/ollama/ollama/blob/main/docs/api.md#parameters-1

Message / tool shape (OpenAI-ish):

    POST /api/chat
    {"model": "llama3.1", "messages": [...], "tools": [...], "stream": false}

Returned message may include a `tool_calls` list, each with
`function.name` and `function.arguments` (a JSON object).
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List

try:
    import urllib.request
    import urllib.error
except ImportError:  # pragma: no cover
    raise

from . import AssistantTurn, ProviderConfig, TextChunkCallback, ToolCall, ToolSpec


class OllamaProvider:
    def __init__(self, cfg: ProviderConfig) -> None:
        self._cfg = cfg

    def send(
        self,
        system: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
    ) -> AssistantTurn:
        # Translate from the Claude-style shape the agent loop keeps
        # internally into the OpenAI-ish one Ollama expects. Content
        # lists with `tool_result` blocks are flattened into separate
        # "tool" messages.
        ollama_messages: List[Dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            role = m.get("role")
            content = m.get("content")
            if role == "user" and isinstance(content, list):
                # tool_result blocks → one tool-role message per result
                # plus a regular user message for any trailing text.
                trailing_text: List[str] = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        ollama_messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": block.get("tool_use_id", ""),
                                "content": _result_to_text(block.get("content")),
                            }
                        )
                    elif isinstance(block, dict) and block.get("type") == "text":
                        trailing_text.append(block.get("text", ""))
                if trailing_text:
                    ollama_messages.append({"role": "user", "content": "\n".join(trailing_text)})
            elif role == "assistant" and isinstance(content, list):
                text_parts: List[str] = []
                tool_calls_payload: List[Dict[str, Any]] = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text_parts.append(block.get("text", ""))
                    elif isinstance(block, dict) and block.get("type") == "tool_use":
                        tool_calls_payload.append(
                            {
                                "id": block.get("id", ""),
                                "type": "function",
                                "function": {
                                    "name": block.get("name", ""),
                                    "arguments": block.get("input", {}),
                                },
                            }
                        )
                entry: Dict[str, Any] = {
                    "role": "assistant",
                    "content": "\n".join(text_parts),
                }
                if tool_calls_payload:
                    entry["tool_calls"] = tool_calls_payload
                ollama_messages.append(entry)
            else:
                ollama_messages.append({"role": role, "content": content})

        tool_payload = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema,
                },
            }
            for t in tools
        ]

        body = json.dumps(
            {
                "model": self._cfg.model,
                "messages": ollama_messages,
                "tools": tool_payload,
                "stream": False,
            }
        ).encode("utf-8")
        url = self._cfg.ollama_url.rstrip("/") + "/api/chat"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as err:
            raise RuntimeError(
                f"Could not reach Ollama at {self._cfg.ollama_url!r}: {err}. "
                "Is the daemon running? Try `ollama serve`."
            ) from err

        msg = payload.get("message") or {}
        text = str(msg.get("content") or "")
        raw_calls = msg.get("tool_calls") or []
        tool_calls: List[ToolCall] = []
        for call in raw_calls:
            fn = call.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_raw": args}
            # Ollama doesn't always send a call id; mint a stable one.
            tool_calls.append(
                ToolCall(
                    id=str(call.get("id") or uuid.uuid4().hex),
                    name=str(fn.get("name") or ""),
                    arguments=dict(args),
                )
            )
        return AssistantTurn(text=text, tool_calls=tool_calls)

    def send_stream(
        self,
        system: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
        on_text: TextChunkCallback,
    ) -> AssistantTurn:
        # Ollama supports streaming, but its tool-use arrives in the
        # final message object either way; for the shape the agent
        # needs we just delegate to send and emit the final text as one
        # chunk. Keeps the tool-call path identical.
        turn = self.send(system, messages, tools)
        if turn.text:
            on_text(turn.text)
        return turn


def _result_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "\n".join(parts)
    return json.dumps(content)
