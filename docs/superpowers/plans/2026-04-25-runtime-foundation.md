# Runtime Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the first testable L-code runtime foundation: package metadata, session tree, event DTOs, prompt/context building, skill discovery, tool registry, and basic built-in tools.

**Architecture:** This phase implements the non-LLM core as focused Python modules under `src/lcode`. The code keeps TUI/server boundaries as DTOs, models session hierarchy explicitly, and exposes tool and context primitives that later AgentLoop, Textual UI, and OpenTelemetry integration can consume.

**Tech Stack:** Python 3.11+, pytest, ruff, mypy, pathlib/dataclasses/typing from the standard library.

---

## File Structure

- Create `pyproject.toml`: package metadata, pytest config, ruff/mypy defaults.
- Create `src/lcode/__init__.py`: package version.
- Create `src/lcode/ids.py`: sortable unique ID helper.
- Create `src/lcode/events.py`: `RuntimeEvent` DTO and event kinds.
- Create `src/lcode/sessions.py`: `SessionState`, `SessionStore`, session tree creation.
- Create `src/lcode/models.py`: `ModelProfile` and environment DTOs.
- Create `src/lcode/context.py`: `EnvironmentInfo`, `SystemPromptBuilder`, `AGENTS.md` loading.
- Create `src/lcode/skills.py`: skill discovery, visible index, `SKILL.md` loading.
- Create `src/lcode/tools/base.py`: tool definitions, registry, result types.
- Create `src/lcode/tools/builtin.py`: `read/glob/grep/write/edit` tools.
- Create `src/lcode/tools/scheduler.py`: readonly/side-effect result ordering scheduler primitive.
- Create `tests/`: focused unit tests for each module.

---

### Task 1: Package Scaffold

**Files:**
- Create: `pyproject.toml`
- Create: `src/lcode/__init__.py`
- Create: `tests/test_import.py`

- [ ] **Step 1: Write the failing import test**

```python
def test_lcode_imports():
    import lcode

    assert lcode.__version__ == "0.1.0"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_import.py -q`
Expected: FAIL because package metadata/module does not exist.

- [ ] **Step 3: Add package scaffold**

```toml
[project]
name = "l-code"
version = "0.1.0"
description = "Local TUI code agent runtime"
requires-python = ">=3.11"
dependencies = []

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]

[tool.ruff]
line-length = 100
target-version = "py311"

[tool.mypy]
python_version = "3.11"
strict = true
```

```python
__version__ = "0.1.0"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_import.py -q`
Expected: PASS.

---

### Task 2: Runtime Events and Sessions

**Files:**
- Create: `src/lcode/ids.py`
- Create: `src/lcode/events.py`
- Create: `src/lcode/sessions.py`
- Create: `tests/test_sessions.py`

- [ ] **Step 1: Write failing session tree tests**

```python
from lcode.sessions import AgentType, SessionStore, SessionStatus


def test_root_and_child_sessions_keep_parent_relationship():
    store = SessionStore()

    root = store.create_root(agent_type=AgentType.MAIN, workspace="/repo")
    child = store.create_child(parent_session_id=root.session_id, agent_type=AgentType.EXPLORE)

    assert child.parent_session_id == root.session_id
    assert child.root_session_id == root.session_id
    assert store.children_of(root.session_id) == [child.session_id]
    assert child.status is SessionStatus.CREATED


def test_session_event_contains_trace_identifiers():
    store = SessionStore()
    root = store.create_root(agent_type=AgentType.MAIN, workspace="/repo")

    event = root.event(kind="session_started", payload={"status": "running"})

    assert event.session_id == root.session_id
    assert event.root_session_id == root.session_id
    assert event.otel_trace_id
    assert event.otel_span_id
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_sessions.py -q`
Expected: FAIL because `lcode.sessions` does not exist.

- [ ] **Step 3: Implement event and session DTOs**

Implement enums for `AgentType` and `SessionStatus`, frozen `RuntimeEvent`, mutable `SessionState`, and `SessionStore.create_root/create_child/children_of`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_sessions.py -q`
Expected: PASS.

---

### Task 3: Skill Discovery and System Prompt Context

**Files:**
- Create: `src/lcode/models.py`
- Create: `src/lcode/skills.py`
- Create: `src/lcode/context.py`
- Create: `tests/test_context.py`

- [ ] **Step 1: Write failing context tests**

```python
from pathlib import Path

from lcode.context import EnvironmentInfo, SystemPromptBuilder, load_agents_memory
from lcode.models import ModelProfile
from lcode.skills import SkillStore


def test_system_prompt_includes_environment_tools_memory_and_skill_index(tmp_path: Path):
    (tmp_path / "AGENTS.md").write_text("Use concise Chinese responses.", encoding="utf-8")
    skill_dir = tmp_path / "skills" / "planner"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: planner\ndescription: Plan work\n---\n# Planner\n",
        encoding="utf-8",
    )

    skills = SkillStore(tmp_path / "skills")
    env = EnvironmentInfo.from_runtime(
        model=ModelProfile(name="GPT", provider="openai", provider_model_id="openai/gpt-5"),
        working_directory=tmp_path,
        workspace_root=tmp_path,
        current_date="2026-04-25",
    )

    prompt = SystemPromptBuilder(
        base_prompt="Base",
        role_definition="Main role",
        environment=env,
        tool_descriptions=["read: Read files"],
        agents_memory=load_agents_memory(tmp_path).content,
        visible_skills=skills.visible_index(),
    ).build()

    assert "Base" in prompt
    assert "Main role" in prompt
    assert "provider_model_id: openai/gpt-5" in prompt
    assert "read: Read files" in prompt
    assert "Use concise Chinese responses." in prompt
    assert "planner" in prompt
    assert "Plan work" in prompt
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_context.py -q`
Expected: FAIL because context modules do not exist.

- [ ] **Step 3: Implement skills and context builder**

Implement `ModelProfile`, `EnvironmentInfo`, `load_agents_memory`, `SkillStore.visible_index/load`, and `SystemPromptBuilder.build`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_context.py -q`
Expected: PASS.

---

### Task 4: Tool Registry and Built-In File Tools

**Files:**
- Create: `src/lcode/tools/__init__.py`
- Create: `src/lcode/tools/base.py`
- Create: `src/lcode/tools/builtin.py`
- Create: `tests/test_tools.py`

- [ ] **Step 1: Write failing tool tests**

```python
from pathlib import Path

from lcode.tools.base import ToolEffect, ToolRegistry
from lcode.tools.builtin import register_builtin_file_tools


def test_builtin_file_tools_read_grep_edit_and_write(tmp_path: Path):
    registry = ToolRegistry()
    register_builtin_file_tools(registry)
    file_path = tmp_path / "app.py"
    file_path.write_text("print('old')\n", encoding="utf-8")

    assert registry.definition("read").effect is ToolEffect.READONLY
    assert registry.call("read", {"path": str(file_path)}).content == "print('old')\n"
    assert registry.call("grep", {"pattern": "old", "path": str(tmp_path)}).data["matches"]

    edit = registry.call("edit", {
        "path": str(file_path),
        "old": "print('old')",
        "new": "print('new')",
    })
    assert edit.ok
    assert file_path.read_text(encoding="utf-8") == "print('new')\n"

    write = registry.call("write", {"path": str(file_path), "content": "x = 1\n"})
    assert write.ok
    assert file_path.read_text(encoding="utf-8") == "x = 1\n"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools.py -q`
Expected: FAIL because tool modules do not exist.

- [ ] **Step 3: Implement registry and file tools**

Implement `ToolDefinition`, `ToolResult`, `ToolRegistry`, and file tools for `read/glob/grep/edit/write`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_tools.py -q`
Expected: PASS.

---

### Task 5: Tool Scheduler Primitive

**Files:**
- Create: `src/lcode/tools/scheduler.py`
- Create: `tests/test_tool_scheduler.py`

- [ ] **Step 1: Write failing scheduler tests**

```python
from lcode.tools.base import ToolEffect
from lcode.tools.scheduler import ToolCallPlan, ToolScheduler


def test_readonly_calls_batch_until_first_side_effect():
    scheduler = ToolScheduler()
    scheduler.add(ToolCallPlan(call_id="1", tool_name="read", effect=ToolEffect.READONLY, args={}))
    scheduler.add(ToolCallPlan(call_id="2", tool_name="grep", effect=ToolEffect.READONLY, args={}))
    scheduler.add(ToolCallPlan(call_id="3", tool_name="write", effect=ToolEffect.SIDE_EFFECT, args={}))
    scheduler.add(ToolCallPlan(call_id="4", tool_name="read", effect=ToolEffect.READONLY, args={}))

    first = scheduler.next_runnable_batch()
    second = scheduler.next_runnable_batch()
    third = scheduler.next_runnable_batch()

    assert [call.call_id for call in first] == ["1", "2"]
    assert [call.call_id for call in second] == ["3"]
    assert [call.call_id for call in third] == ["4"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tool_scheduler.py -q`
Expected: FAIL because scheduler does not exist.

- [ ] **Step 3: Implement scheduler**

Implement queueing that batches consecutive readonly calls and emits side-effect calls one at a time.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_tool_scheduler.py -q`
Expected: PASS.

---

## Self-Review

- Spec coverage in this phase: package foundation, session tree, events, prompt/environment, skill index/load foundation, tool registry, file tools, and scheduler semantics.
- Deferred to next plan: AgentService thread bridge, AgentLoop with ModelClient streaming, task child-session execution, compaction runtime, OpenTelemetry exporter, Textual TUI.
- Placeholder scan: no `TBD`, `TODO`, or undefined task handoffs remain in this plan.
- Type consistency: `AgentType`, `SessionStatus`, `RuntimeEvent`, `ModelProfile`, `ToolEffect`, `ToolRegistry`, and `ToolScheduler` names are consistent across tasks.
