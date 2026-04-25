from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SkillIndexEntry:
    name: str
    description: str
    path: Path
    files_preview: tuple[str, ...]

    def render(self) -> str:
        files = ", ".join(self.files_preview) if self.files_preview else "none"
        return (
            f"- name: {self.name}\n"
            f"  description: {self.description}\n"
            f"  path: {self.path}\n"
            f"  files_preview: {files}"
        )


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    name: str
    description: str
    root_path: Path
    skill_md_content: str
    files_preview: tuple[str, ...]
    directories: tuple[str, ...]


class SkillStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def visible_index(self) -> list[SkillIndexEntry]:
        if not self.root.exists():
            return []
        entries: list[SkillIndexEntry] = []
        for skill_md in sorted(self.root.glob("*/SKILL.md")):
            content = skill_md.read_text(encoding="utf-8")
            metadata = _parse_skill_metadata(content)
            entries.append(
                SkillIndexEntry(
                    name=metadata["name"] or skill_md.parent.name,
                    description=metadata["description"],
                    path=skill_md.parent,
                    files_preview=_files_preview(skill_md.parent),
                )
            )
        return entries

    def load(self, name: str) -> LoadedSkill:
        for entry in self.visible_index():
            if entry.name == name:
                content = (entry.path / "SKILL.md").read_text(encoding="utf-8")
                directories = tuple(
                    str(path.relative_to(entry.path))
                    for path in sorted(entry.path.rglob("*"))
                    if path.is_dir()
                )
                return LoadedSkill(
                    name=entry.name,
                    description=entry.description,
                    root_path=entry.path,
                    skill_md_content=content,
                    files_preview=entry.files_preview,
                    directories=directories,
                )
        raise KeyError(f"Unknown skill: {name}")


def _files_preview(root: Path, limit: int = 10) -> tuple[str, ...]:
    files = [
        str(path.relative_to(root))
        for path in sorted(root.rglob("*"))
        if path.is_file()
    ]
    return tuple(files[:limit])


def _parse_skill_metadata(content: str) -> dict[str, str]:
    metadata = {"name": "", "description": ""}
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return metadata
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, separator, value = line.partition(":")
        if separator and key.strip() in metadata:
            metadata[key.strip()] = value.strip().strip('"')
    return metadata
