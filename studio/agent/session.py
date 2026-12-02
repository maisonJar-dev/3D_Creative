"""One chat session per project: a streaming, manual tool-use loop.

History is append-only (never edited) and saved to chat.json after every step, so a restart
resumes the conversation, and thinking blocks are always passed back exactly as received.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic

from studio.agent.prompts import SYSTEM_PROMPT
from studio.agent.tools import ToolContext, ToolRegistry
from studio.events import EventBus

log = logging.getLogger(__name__)
Event = dict[str, Any]
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_JSON_RETRIES = 2


@dataclass
class Turn:
    content: list[dict[str, Any]]
    stop_reason: str | None


class ModelClient(Protocol):
    async def turn(
        self,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        on_event: Callable[[Event], None],
    ) -> Turn: ...


class AnthropicModel:
    """Claude via the Messages API: streaming, adaptive thinking, caching, refusal fallback."""

    def __init__(self, client: anthropic.AsyncAnthropic, model: str, effort: str) -> None:
        self.client, self.model, self.effort = client, model, effort

    async def turn(
        self,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        on_event: Callable[[Event], None],
        effort: str | None = None,
    ) -> Turn:
        async with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=64000,
            system=[{"type": "text", "text": system}],
            tools=tools,  # type: ignore[arg-type]
            messages=messages,  # type: ignore[arg-type]
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": effort or self.effort},  # type: ignore[typeddict-item]
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            async for event in stream:
                if event.type == "content_block_start":
                    block = event.content_block
                    if block.type == "tool_use":
                        on_event({"event": "tool_start", "name": block.name})
                    elif block.type in ("text", "thinking"):
                        on_event({"event": "block_start", "kind": block.type})
                elif event.type == "content_block_delta":
                    delta = event.delta
                    if delta.type == "text_delta":
                        on_event({"event": "text", "text": delta.text})
                    elif delta.type == "thinking_delta":
                        on_event({"event": "thinking", "text": delta.thinking})
            final = await stream.get_final_message()
        content = [b.model_dump(mode="json", exclude_none=True) for b in final.content]
        return Turn(content, final.stop_reason)


class AgentSession:
    def __init__(
        self, ctx: ToolContext, registry: ToolRegistry, bus: EventBus, model: ModelClient | None
    ) -> None:
        self.ctx, self.registry, self.bus, self.model = ctx, registry, bus, model
        self.messages: list[dict[str, Any]] = self._load()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[Any] | None = None

    # ---------------------------------------------------------------- persistence
    def _load(self) -> list[dict[str, Any]]:
        path = self.ctx.project.chat_json
        return json.loads(path.read_text()) if path.exists() else []

    def _save(self) -> None:
        path = self.ctx.project.chat_json
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.messages))
        tmp.replace(path)

    def _publish(self, event: Event) -> None:
        self.bus.publish(self.ctx.project.name, {"type": "chat", **event})

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    # ---------------------------------------------------------------- public API
    async def send(self, text: str, deep: bool = False) -> None:
        """deep=True runs this message at "xhigh" effort (slower, costs more, and resets the
        prompt cache for the turn); for hard creative calls like the kickoff."""
        if self.model is None:
            self._publish(
                {
                    "event": "error",
                    "text": "Claude is not connected: set "
                    "ANTHROPIC_API_KEY (see README) and restart. Every pipeline button "
                    "still works without it.",
                }
            )
            return
        if self.busy:
            self._publish({"event": "error", "text": "Still working on the last message."})
            return
        async with self._lock:
            self._task = asyncio.current_task()
            try:
                await self._run(text, "xhigh" if deep else None)
            except asyncio.CancelledError:
                self._publish({"event": "stopped"})
            except anthropic.AuthenticationError:
                self._publish({"event": "error", "text": "The Anthropic API key was rejected."})
            except anthropic.RateLimitError:
                self._publish(
                    {"event": "error", "text": "Rate limited by the API; try again in a minute."}
                )
            except anthropic.APIStatusError as exc:
                self._publish(
                    {"event": "error", "text": f"API error {exc.status_code}: {exc.message}"}
                )
            except anthropic.APIConnectionError:
                self._publish({"event": "error", "text": "Could not reach the Anthropic API."})
            except Exception as exc:
                log.exception("agent turn failed")
                self._publish({"event": "error", "text": f"Internal error: {exc}"})
            finally:
                self._task = None
                self._publish({"event": "turn_end"})
                self.bus.publish(self.ctx.project.name, {"type": "status_changed"})

    def cancel(self) -> bool:
        if self._task and not self._task.done():
            self._task.cancel()
            return True
        return False

    # ---------------------------------------------------------------- the loop
    def _append_user_text(self, text: str) -> None:
        last = self.messages[-1] if self.messages else None
        block = {"type": "text", "text": text}
        if (
            last
            and last["role"] == "user"
            and all(b.get("type") == "text" for b in _blocks(last["content"]))
        ):
            last["content"] = [*_blocks(last["content"]), block]  # stopped turn: merge, stay valid
        else:
            self.messages.append({"role": "user", "content": [block]})
        self._save()

    async def _run(self, text: str, effort: str | None = None) -> None:
        assert self.model is not None
        self._append_user_text(text)
        tools = self.registry.definitions()
        json_retries = 0
        while True:
            try:
                turn = await self.model.turn(
                    SYSTEM_PROMPT, tools, self.messages, self._publish, effort
                )
                json_retries = 0
            except ValueError:  # the SDK could not parse a streamed tool input at all
                json_retries += 1
                if json_retries > MAX_JSON_RETRIES:
                    raise
                continue
            self.messages.append({"role": "assistant", "content": turn.content})
            self._save()

            if turn.stop_reason == "pause_turn":
                continue
            tool_uses = [b for b in turn.content if b.get("type") == "tool_use"]
            if turn.stop_reason == "refusal":
                self._publish({"event": "error", "text": "Claude declined that request."})
                self._answer(tool_uses, [], "Not run: the response was declined.")
                return
            if not tool_uses:
                return
            if turn.stop_reason == "max_tokens":
                self._answer(tool_uses, [], "Not run: the tool input was cut off (max_tokens).")
                return
            await self._run_tools(tool_uses)

    async def _run_tools(self, tool_uses: list[dict[str, Any]]) -> None:
        results: list[dict[str, Any]] = []
        try:
            for block in tool_uses:
                self._publish(
                    {
                        "event": "tool_call",
                        "name": block["name"],
                        "input": _short(block.get("input")),
                    }
                )
                content, is_error = await self.registry.call(
                    block["name"], block.get("input"), self.ctx
                )
                result = {"type": "tool_result", "tool_use_id": block["id"], "content": content}
                if is_error:
                    result["is_error"] = True
                results.append(result)
                self._publish(
                    {
                        "event": "tool_result",
                        "name": block["name"],
                        "ok": not is_error,
                        "text": _summary(content),
                    }
                )
        finally:
            self._answer(tool_uses, results, "Cancelled by the user.")

    def _answer(
        self, tool_uses: list[dict[str, Any]], results: list[dict[str, Any]], reason: str
    ) -> None:
        """Every tool_use must get a tool_result, even when a turn is cut short."""
        done = {r["tool_use_id"] for r in results}
        results += [
            {"type": "tool_result", "tool_use_id": b["id"], "content": reason, "is_error": True}
            for b in tool_uses
            if b["id"] not in done
        ]
        if results:
            self.messages.append({"role": "user", "content": results})
            self._save()

    # ---------------------------------------------------------------- UI view
    def transcript(self) -> list[Event]:
        """The conversation as the chat panel shows it (no images, no raw JSON)."""
        out: list[Event] = []
        for msg in self.messages:
            for b in _blocks(msg["content"]):
                kind = b.get("type")
                if msg["role"] == "user" and kind == "text":
                    out.append({"role": "user", "text": b["text"]})
                elif kind == "tool_result":
                    out.append(
                        {
                            "role": "tool_result",
                            "ok": not b.get("is_error"),
                            "text": _summary(b.get("content")),
                        }
                    )
                elif kind == "text":
                    out.append({"role": "assistant", "text": b["text"]})
                elif kind == "thinking" and b.get("thinking"):
                    out.append({"role": "thinking", "text": b["thinking"]})
                elif kind == "tool_use":
                    out.append({"role": "tool", "name": b["name"], "input": _short(b.get("input"))})
        return out


def _blocks(content: Any) -> list[dict[str, Any]]:
    return [{"type": "text", "text": content}] if isinstance(content, str) else list(content)


def _short(value: Any, limit: int = 160) -> str:
    text = json.dumps(value, ensure_ascii=False) if value is not None else ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _summary(content: Any, limit: int = 280) -> str:
    if isinstance(content, str):
        text = content
    else:
        parts = [b.get("text", "") for b in content or [] if b.get("type") == "text"]
        images = sum(1 for b in content or [] if b.get("type") == "image")
        text = " ".join(parts) + (f" [{images} image(s)]" if images else "")
    return text if len(text) <= limit else text[: limit - 1] + "…"
