from __future__ import annotations

import hashlib
import platform
from dataclasses import dataclass
from pathlib import Path

from lcode.models import ModelProfile
from lcode.skills import SkillIndexEntry


@dataclass(frozen=True, slots=True)
class AgentsMemory:
    path: Path
    exists: bool
    content: str
    content_hash: str
    size: int


@dataclass(frozen=True, slots=True)
class RoleDefinition:
    path: Path
    exists: bool
    content: str
    content_hash: str
    size: int


@dataclass(frozen=True, slots=True)
class EnvironmentInfo:
    model: str
    provider_model_id: str
    working_directory: Path
    workspace_root: Path
    is_git_repo: bool
    platform: str
    current_date: str

    @classmethod
    def from_runtime(
        cls,
        *,
        model: ModelProfile,
        working_directory: str | Path,
        workspace_root: str | Path,
        current_date: str,
    ) -> EnvironmentInfo:
        root = Path(workspace_root)
        return cls(
            model=model.name,
            provider_model_id=model.provider_model_id,
            working_directory=Path(working_directory),
            workspace_root=root,
            is_git_repo=(root / ".git").exists() or _inside_git_worktree(root),
            platform=platform.platform(),
            current_date=current_date,
        )

    def render(self) -> str:
        return "\n".join(
            [
                "environment:",
                f"  model: {self.model}",
                f"  provider_model_id: {self.provider_model_id}",
                f"  working_directory: {self.working_directory}",
                f"  workspace_root: {self.workspace_root}",
                f"  is_git_repo: {str(self.is_git_repo).lower()}",
                f"  platform: {self.platform}",
                f"  current_date: {self.current_date}",
            ]
        )


@dataclass(frozen=True, slots=True)
class SystemPromptBuilder:
    base_prompt: str
    role_definition: str
    environment: EnvironmentInfo
    tool_descriptions: list[str]
    agents_memory: str
    visible_skills: list[SkillIndexEntry]
    compaction_summary: str = ""

    def build(self) -> str:
        sections = [
            ("base system prompt", self.base_prompt),
            ("agent role definition", self.role_definition),
            ("environment", self.environment.render()),
            ("tool descriptions", "\n".join(self.tool_descriptions)),
            ("AGENTS.md memory", self.agents_memory),
            ("visible skills index", self._render_skills()),
            ("compaction summary", self.compaction_summary),
        ]
        rendered = [
            f"## {title}\n{body.strip()}"
            for title, body in sections
            if body.strip()
        ]
        return "\n\n".join(rendered)

    def _render_skills(self) -> str:
        if not self.visible_skills:
            return "No visible skills."
        return "\n".join(skill.render() for skill in self.visible_skills)


def load_agents_memory(workspace_root: str | Path) -> AgentsMemory:
    path = Path(workspace_root) / "AGENTS.md"
    if not path.exists():
        return AgentsMemory(path=path, exists=False, content="", content_hash="", size=0)
    content = path.read_text(encoding="utf-8")
    return AgentsMemory(
        path=path,
        exists=True,
        content=content,
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        size=len(content.encode("utf-8")),
    )


def load_role_definition(
    workspace_root: str | Path,
    *,
    agent_type: str,
    fallback: str,
) -> RoleDefinition:
    path = Path(workspace_root) / "prompts" / "agents" / f"{agent_type}.txt"
    if path.exists():
        content = path.read_text(encoding="utf-8")
        exists = True
    else:
        content = fallback
        exists = False
    return RoleDefinition(
        path=path,
        exists=exists,
        content=content,
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        size=len(content.encode("utf-8")),
    )


def _inside_git_worktree(path: Path) -> bool:
    current = path.resolve()
    return any((parent / ".git").exists() for parent in (current, *current.parents))
