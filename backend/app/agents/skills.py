"""Les fiches de méthode du dossier skills/. Un seul dossier pour les trois agents : une seule définition par terme."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .errors import ToolInputError

FOLDER = Path(__file__).with_name("skills")


@dataclass(frozen=True)
class Skill:
    name: str
    title: str
    when: str
    content: str


class SkillLibrary:
    def __init__(self, folder: Path = FOLDER) -> None:
        self.skills: dict[str, Skill] = {}
        for path in sorted(folder.glob("*.md")):
            _, header, content = path.read_text(encoding="utf-8").split("---\n", 2)
            info = yaml.safe_load(header)
            self.skills[path.stem] = Skill(path.stem, info["titre"], info["quand"], content.strip())

    def open(self, name: str) -> Skill:
        skill = self.skills.get(name.strip().lower().removesuffix(".md"))
        if skill is None:
            raise ToolInputError(f"La fiche « {name} » n'existe pas. Fiches : {', '.join(self.skills)}")
        return skill

    def describe(self) -> str:
        return "\n".join(f"- {skill.name} : {skill.title}. Utile si {skill.when}." for skill in self.skills.values())
