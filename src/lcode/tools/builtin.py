from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from lcode.skills import SkillStore
from lcode.tools.base import ToolDefinition, ToolEffect, ToolRegistry, ToolResult


def register_builtin_file_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="read",
            description="Read a UTF-8 text file.",
            input_schema={"type": "object", "required": ["path"]},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        _read,
    )
    registry.register(
        ToolDefinition(
            name="glob",
            description="Find filesystem paths matching a glob pattern.",
            input_schema={"type": "object", "required": ["pattern"]},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        _glob,
    )
    registry.register(
        ToolDefinition(
            name="grep",
            description="Search UTF-8 text files with a regular expression.",
            input_schema={"type": "object", "required": ["pattern", "path"]},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        _grep,
    )
    registry.register(
        ToolDefinition(
            name="edit",
            description="Replace exact text in a UTF-8 text file.",
            input_schema={"type": "object", "required": ["path", "old", "new"]},
            output_schema={"type": "object"},
            effect=ToolEffect.SIDE_EFFECT,
        ),
        _edit,
    )
    registry.register(
        ToolDefinition(
            name="write",
            description="Write a full UTF-8 text file.",
            input_schema={"type": "object", "required": ["path", "content"]},
            output_schema={"type": "object"},
            effect=ToolEffect.SIDE_EFFECT,
        ),
        _write,
    )


def register_builtin_process_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="bash",
            description="Run a shell command in a working directory.",
            input_schema={"type": "object", "required": ["cmd"]},
            output_schema={"type": "object"},
            effect=ToolEffect.SIDE_EFFECT,
        ),
        _bash,
    )


def register_builtin_skill_tools(registry: ToolRegistry, *, skill_root: str | Path) -> None:
    store = SkillStore(skill_root)

    def skill_handler(args: dict[str, Any]) -> ToolResult:
        return _skill(args, store=store)

    registry.register(
        ToolDefinition(
            name="skill",
            description="List visible skills or load a full SKILL.md by name.",
            input_schema={"type": "object", "required": ["action"]},
            output_schema={"type": "object"},
            effect=ToolEffect.READONLY,
        ),
        skill_handler,
    )


def register_builtin_task_tool(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="task",
            description="Start a background child agent session for delegated work.",
            input_schema={
                "type": "object",
                "required": ["agent_type", "prompt"],
                "properties": {
                    "agent_type": {"type": "string", "enum": ["explore", "general"]},
                    "prompt": {"type": "string"},
                    "title": {"type": "string"},
                    "context_refs": {"type": "array", "items": {"type": "string"}},
                },
            },
            output_schema={"type": "object"},
            effect=ToolEffect.SIDE_EFFECT,
            available_to=("main", "general"),
        ),
        _task_placeholder,
    )


def _read(args: dict[str, Any]) -> ToolResult:
    path = Path(str(args["path"]))
    content = path.read_text(encoding="utf-8")
    return ToolResult(ok=True, content=content, data={"path": str(path), "size": len(content)})


def _glob(args: dict[str, Any]) -> ToolResult:
    root = Path(str(args.get("path", ".")))
    pattern = str(args["pattern"])
    matches = sorted(str(path) for path in root.glob(pattern))
    return ToolResult(ok=True, content="\n".join(matches), data={"matches": matches})


def _grep(args: dict[str, Any]) -> ToolResult:
    root = Path(str(args["path"]))
    pattern = re.compile(str(args["pattern"]))
    paths = [root] if root.is_file() else [path for path in root.rglob("*") if path.is_file()]
    matches: list[dict[str, Any]] = []
    for path in sorted(paths):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for line_number, line in enumerate(lines, start=1):
            if pattern.search(line):
                matches.append(
                    {"path": str(path), "line": line_number, "text": line}
                )
    return ToolResult(ok=True, content="\n".join(match["text"] for match in matches), data={"matches": matches})


def _edit(args: dict[str, Any]) -> ToolResult:
    path = Path(str(args["path"]))
    old = str(args["old"])
    new = str(args["new"])
    content = path.read_text(encoding="utf-8")
    if old not in content:
        return ToolResult(ok=False, error="Exact text not found", data={"path": str(path)})
    updated = content.replace(old, new, 1)
    path.write_text(updated, encoding="utf-8")
    return ToolResult(ok=True, data={"path": str(path), "replacements": 1})


def _write(args: dict[str, Any]) -> ToolResult:
    path = Path(str(args["path"]))
    content = str(args["content"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return ToolResult(ok=True, data={"path": str(path), "size": len(content)})


def _bash(args: dict[str, Any]) -> ToolResult:
    cmd = str(args["cmd"])
    cwd = Path(str(args.get("cwd", ".")))
    timeout_seconds = float(args.get("timeout_seconds", 30))
    completed = subprocess.run(
        cmd,
        cwd=cwd,
        shell=True,
        text=True,
        capture_output=True,
        timeout=timeout_seconds,
        check=False,
    )
    return ToolResult(
        ok=True,
        content=completed.stdout,
        data={
            "cmd": cmd,
            "cwd": str(cwd),
            "exit_code": completed.returncode,
            "stderr": completed.stderr,
        },
    )


def _skill(args: dict[str, Any], *, store: SkillStore) -> ToolResult:
    action = str(args["action"])
    if action == "list":
        skills = [
            {
                "name": entry.name,
                "description": entry.description,
                "path": str(entry.path),
                "files_preview": list(entry.files_preview),
            }
            for entry in store.visible_index()
        ]
        return ToolResult(ok=True, data={"skills": skills})
    if action == "load":
        loaded = store.load(str(args["name"]))
        return ToolResult(
            ok=True,
            content=loaded.skill_md_content,
            data={
                "name": loaded.name,
                "description": loaded.description,
                "root_path": str(loaded.root_path),
                "files_preview": list(loaded.files_preview),
                "directories": list(loaded.directories),
            },
        )
    return ToolResult(ok=False, error=f"Unknown skill action: {action}")


def _task_placeholder(args: dict[str, Any]) -> ToolResult:
    _ = args
    return ToolResult(ok=False, error="task is handled by AgentLoop")
