"""Les consignes des agents. Le texte est dans prompts/*.md : on peut le relire et le corriger sans toucher au code."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from string import Template

FOLDER = Path(__file__).with_name("prompts")


def load_prompt(name: str, *, entreprises: str, mesures: str, fiches: str) -> str:
    values = {"entreprises": entreprises, "mesures": mesures, "fiches": fiches, "date": f"{date.today():%d/%m/%Y}"}
    values["commun"] = _read("commun").substitute(values).strip()
    return _read(name).substitute(values).strip()


def _read(name: str) -> Template:
    return Template((FOLDER / f"{name}.md").read_text(encoding="utf-8"))
