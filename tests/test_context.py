from pathlib import Path

from lcode.context import (
    EnvironmentInfo,
    SystemPromptBuilder,
    load_agents_memory,
    load_role_definition,
)
from lcode.models import ModelProfile
from lcode.skills import SkillStore


def test_system_prompt_includes_environment_tools_memory_and_skill_index(tmp_path: Path) -> None:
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


def test_system_prompt_includes_compaction_summary_when_provided(tmp_path: Path) -> None:
    env = EnvironmentInfo.from_runtime(
        model=ModelProfile(name="echo", provider="local", provider_model_id="local/echo"),
        working_directory=tmp_path,
        workspace_root=tmp_path,
        current_date="2026-04-26",
    )

    prompt = SystemPromptBuilder(
        base_prompt="Base",
        role_definition="Role",
        environment=env,
        tool_descriptions=[],
        agents_memory="",
        visible_skills=[],
        compaction_summary="prior conversation summary",
    ).build()

    assert "compaction summary" in prompt
    assert "prior conversation summary" in prompt


def test_system_prompt_omits_compaction_summary_when_empty(tmp_path: Path) -> None:
    env = EnvironmentInfo.from_runtime(
        model=ModelProfile(name="echo", provider="local", provider_model_id="local/echo"),
        working_directory=tmp_path,
        workspace_root=tmp_path,
        current_date="2026-04-26",
    )

    prompt = SystemPromptBuilder(
        base_prompt="Base",
        role_definition="Role",
        environment=env,
        tool_descriptions=[],
        agents_memory="",
        visible_skills=[],
    ).build()

    assert "compaction summary" not in prompt


def test_role_definition_loads_agent_prompt_file(tmp_path: Path) -> None:
    prompt_dir = tmp_path / "prompts" / "agents"
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "main.txt").write_text("You are the main agent.", encoding="utf-8")

    role = load_role_definition(tmp_path, agent_type="main", fallback="Fallback role")

    assert role.exists
    assert role.content == "You are the main agent."
    assert role.path == prompt_dir / "main.txt"
    assert role.content_hash
    assert role.size == len("You are the main agent.".encode("utf-8"))


def test_role_definition_uses_fallback_when_file_is_missing(tmp_path: Path) -> None:
    role = load_role_definition(tmp_path, agent_type="explore", fallback="Fallback role")

    assert not role.exists
    assert role.content == "Fallback role"
    assert role.path == tmp_path / "prompts" / "agents" / "explore.txt"
