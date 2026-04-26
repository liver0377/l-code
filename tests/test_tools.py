from pathlib import Path

from lcode.tools.base import ToolContext, ToolDefinition, ToolEffect, ToolRegistry, ToolResult
from lcode.tools.builtin import (
    register_builtin_file_tools,
    register_builtin_process_tools,
    register_builtin_skill_tools,
    register_builtin_task_tool,
)


def test_builtin_file_tools_read_grep_edit_and_write(tmp_path: Path) -> None:
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    file_path = tmp_path / "app.py"
    file_path.write_text("print('old')\n", encoding="utf-8")

    assert registry.definition("read").effect is ToolEffect.READONLY
    assert registry.call("read", {"path": str(file_path)}).content == "print('old')\n"
    assert registry.call("grep", {"pattern": "old", "path": str(tmp_path)}).data["matches"]

    edit = registry.call(
        "edit",
        {
            "path": str(file_path),
            "old": "print('old')",
            "new": "print('new')",
        },
    )
    assert edit.ok
    assert file_path.read_text(encoding="utf-8") == "print('new')\n"

    write = registry.call("write", {"path": str(file_path), "content": "x = 1\n"})
    assert write.ok
    assert file_path.read_text(encoding="utf-8") == "x = 1\n"


def test_bash_tool_runs_command_and_captures_output(tmp_path: Path) -> None:
    registry = ToolRegistry()
    register_builtin_process_tools(registry)

    result = registry.call(
        "bash",
        {"cmd": "printf hello", "cwd": str(tmp_path), "timeout_seconds": 5},
    )

    assert registry.definition("bash").effect is ToolEffect.SIDE_EFFECT
    assert result.ok
    assert result.content == "hello"
    assert result.data["exit_code"] == 0
    assert result.data["stderr"] == ""


def test_skill_tool_lists_and_loads_skill(tmp_path: Path) -> None:
    skill_root = tmp_path / "skills"
    skill_dir = skill_root / "planner"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: planner\ndescription: Plan work\n---\n# Planner\n",
        encoding="utf-8",
    )
    (skill_dir / "notes.txt").write_text("extra", encoding="utf-8")
    registry = ToolRegistry()
    register_builtin_skill_tools(registry, skill_root=skill_root)

    listed = registry.call("skill", {"action": "list"})
    loaded = registry.call("skill", {"action": "load", "name": "planner"})

    assert registry.definition("skill").effect is ToolEffect.READONLY
    assert listed.ok
    assert listed.data["skills"][0]["name"] == "planner"
    assert loaded.ok
    assert loaded.data["name"] == "planner"
    assert "# Planner" in loaded.content
    assert loaded.data["files_preview"] == ["SKILL.md", "notes.txt"]


def test_task_tool_is_registered_for_model_schema() -> None:
    registry = ToolRegistry()
    register_builtin_task_tool(registry)

    definition = registry.definition("task")

    assert definition.effect is ToolEffect.SIDE_EFFECT
    assert "agent_type" in definition.input_schema["properties"]
    assert "prompt" in definition.input_schema["required"]


def test_all_builtin_tools_have_properties_in_schema(tmp_path: Path) -> None:
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    register_builtin_process_tools(registry)
    register_builtin_skill_tools(registry, skill_root=tmp_path / "skills")
    register_builtin_task_tool(registry)

    for tool in registry.list_tools():
        assert "properties" in tool.input_schema, f"tool '{tool.name}' is missing 'properties' in input_schema"
        for required_param in tool.input_schema.get("required", []):
            assert required_param in tool.input_schema["properties"], (
                f"tool '{tool.name}' required param '{required_param}' missing from properties"
            )


def test_tool_registry_filters_by_agent_type() -> None:
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    register_builtin_process_tools(registry)
    register_builtin_skill_tools(registry, skill_root="/tmp/skills")
    register_builtin_task_tool(registry)

    main_tools = {t.name for t in registry.list_tools("main")}
    explore_tools = {t.name for t in registry.list_tools("explore")}
    compaction_tools = {t.name for t in registry.list_tools("compaction")}

    assert "edit" in main_tools
    assert "write" in main_tools
    assert "task" in main_tools
    assert "edit" not in explore_tools
    assert "write" not in explore_tools
    assert "task" not in explore_tools
    assert "read" in explore_tools
    assert "bash" in explore_tools
    assert len(compaction_tools) == 0


def test_tool_registry_passes_tool_context_to_handler() -> None:
    registry = ToolRegistry()
    seen: list[ToolContext | None] = []

    def handler(args: dict[str, object], tool_context: ToolContext | None = None) -> ToolResult:
        seen.append(tool_context)
        return ToolResult(ok=True, data={"args": args})

    registry.register(
        ToolDefinition(
            name="capture",
            description="Capture tool context.",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        handler,
    )

    result = registry.call(
        "capture",
        {"value": 1},
        tool_context=ToolContext(session_id="sess_1", agent_type="main", workspace_root="/repo"),
    )

    assert result.ok
    assert seen == [ToolContext(session_id="sess_1", agent_type="main", workspace_root="/repo")]
