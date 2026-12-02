import asyncio
import json
from collections.abc import Callable
from typing import Any

from studio.agent.session import AgentSession, Turn
from studio.agent.tools import ToolContext, build_registry
from studio.config import get_settings
from studio.events import EventBus
from studio.jobs import JobManager
from studio.pipeline.service import Pipeline
from studio.projects import Project


class ScriptedModel:
    """Plays back canned assistant turns and records what it was sent."""

    def __init__(self, turns: list[Turn]) -> None:
        self.turns = turns
        self.seen: list[list[dict[str, Any]]] = []
        self.efforts: list[str | None] = []

    async def turn(
        self,
        system: str,
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        on_event: Callable[[dict[str, Any]], None],
        effort: str | None = None,
    ) -> Turn:
        self.efforts.append(effort)
        self.seen.append(json.loads(json.dumps(messages)))
        return self.turns.pop(0)


def tool_use(id_: str, name: str, input_: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": id_, "name": name, "input": input_}


def session_for(project: Project, pipeline: Pipeline, model: ScriptedModel) -> AgentSession:
    bus = EventBus()
    ctx = ToolContext(project, pipeline, JobManager(bus, project.root.parent), get_settings())
    return AgentSession(ctx, build_registry(), bus, model)


def test_tool_schemas_are_self_contained() -> None:
    for d in build_registry().definitions():
        text = json.dumps(d["input_schema"])
        assert "$ref" not in text and "$defs" not in text, d["name"]


def test_tool_loop_runs_tools_and_persists_history(project: Project, pipeline: Pipeline) -> None:
    model = ScriptedModel(
        [
            Turn(
                [
                    {"type": "text", "text": "Reading your deck."},
                    tool_use("t1", "extract_deck", {}),
                ],
                "tool_use",
            ),
            Turn([{"type": "text", "text": "Three slides. Pick a style?"}], "end_turn"),
        ]
    )
    s = session_for(project, pipeline, model)
    asyncio.run(s.send("Here's my deck"))

    roles = [m["role"] for m in s.messages]
    assert roles == ["user", "assistant", "user", "assistant"]
    result = s.messages[2]["content"][0]
    assert result["tool_use_id"] == "t1" and "is_error" not in result
    assert "Robots That Learn" in result["content"]
    assert project.slides_json.exists()
    # A new session on the same project resumes the same history.
    assert session_for(project, pipeline, ScriptedModel([])).messages == s.messages
    assert [t["role"] for t in s.transcript()][:3] == ["user", "assistant", "tool"]


def test_bad_tool_input_goes_back_as_error(project: Project, pipeline: Pipeline) -> None:
    model = ScriptedModel(
        [
            Turn([tool_use("t1", "set_style", {"style": {"accent": "blue-ish"}})], "tool_use"),
            Turn([{"type": "text", "text": "Fixed."}], "end_turn"),
        ]
    )
    s = session_for(project, pipeline, model)
    asyncio.run(s.send("make it blue"))
    result = s.messages[2]["content"][0]
    assert result["is_error"] is True
    assert "accent" in result["content"]
    assert not project.style_json.exists()


def test_stopping_mid_tool_keeps_history_valid(project: Project, pipeline: Pipeline) -> None:
    async def scenario() -> AgentSession:
        model = ScriptedModel(
            [
                Turn(
                    [tool_use("t1", "extract_deck", {}), tool_use("t2", "get_status", {})],
                    "tool_use",
                )
            ]
        )
        s = session_for(project, pipeline, model)
        original = s.registry.call

        async def slow_call(name: str, raw: Any, ctx: ToolContext) -> tuple[Any, bool]:
            if name == "get_status":
                await asyncio.sleep(10)
            return await original(name, raw, ctx)

        s.registry.call = slow_call  # type: ignore[method-assign]
        task = asyncio.create_task(s.send("go"))
        await asyncio.sleep(0.5)
        assert s.cancel()
        await task
        return s

    s = asyncio.run(scenario())
    results = s.messages[-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert results[1]["is_error"] and "Cancelled" in results[1]["content"]


def test_no_api_key_explains_instead_of_crashing(project: Project, pipeline: Pipeline) -> None:
    bus = EventBus()
    q = bus.subscribe(project.name)
    ctx = ToolContext(project, pipeline, JobManager(bus, project.root.parent), get_settings())
    asyncio.run(AgentSession(ctx, build_registry(), bus, None).send("hi"))
    assert "ANTHROPIC_API_KEY" in q.get_nowait()["text"]


def test_think_harder_raises_effort_for_that_message_only(
    project: Project, pipeline: Pipeline
) -> None:
    model = ScriptedModel(
        [
            Turn([{"type": "text", "text": "Deep answer."}], "end_turn"),
            Turn([{"type": "text", "text": "Normal answer."}], "end_turn"),
        ]
    )
    s = session_for(project, pipeline, model)
    asyncio.run(s.send("Plan the style", deep=True))
    asyncio.run(s.send("Thanks"))
    assert model.efforts == ["xhigh", None]
