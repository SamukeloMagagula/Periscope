"""Anthropic Claude provider.

Uses the official `anthropic` Python SDK. Tool-use follows the native
Messages API shape: each assistant turn may return content blocks of
type `text` and/or `tool_use`; a follow-up user turn feeds results
back as `tool_result` blocks keyed by the original `tool_use_id`.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List

from . import AssistantTurn, ProviderConfig, ToolCall, ToolSpec


class ClaudeProvider:
    def __init__(self, cfg: ProviderConfig) -> None:
        try:
            from anthropic import Anthropic
        except ImportError as err:  # pragma: no cover
            raise ImportError(
                "`anthropic` package is required for the Claude provider. "
                "Install with: pip install anthropic"
            ) from err
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set; export it before starting "
                "Periscope, or switch to the Ollama provider in config."
            )
        self._client = Anthropic(api_key=api_key)
        self._cfg = cfg

    def send(
        self,
        system: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
    ) -> AssistantTurn:
        # The Messages API wants plain dicts for tools.
        tool_payload = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
            }
            for t in tools
        ]
        resp = self._client.messages.create(
            model=self._cfg.model,
            system=system,
            messages=messages,
            tools=tool_payload,
            max_tokens=self._cfg.max_tokens,
        )

        text_parts: List[str] = []
        tool_calls: List[ToolCall] = []
        for block in resp.content:
            btype = getattr(block, "type", None)
            if btype == "text":
                text_parts.append(getattr(block, "text", "") or "")
            elif btype == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=getattr(block, "id", ""),
                        name=getattr(block, "name", ""),
                        arguments=dict(getattr(block, "input", {}) or {}),
                    )
                )
        return AssistantTurn(
            text="".join(text_parts),
            tool_calls=tool_calls,
            stop_reason=getattr(resp, "stop_reason", "end_turn") or "end_turn",
        )
