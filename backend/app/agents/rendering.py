"""Met la réponse en Markdown. Le texte garde ses numéros, et chaque document SEC apparaît une seule fois, avec son lien.
Le LLM n'écrit jamais un lien.
"""
from __future__ import annotations

from .contracts import Answer, Evidence
from .formatting import show


def to_markdown(answer: Answer) -> str:
    parts = [answer.text]
    if answer.missing:
        parts.append("**Ce qui manque**\n" + "\n".join(f"- {item}" for item in answer.missing))
    used = _used(answer)
    if calculations := [item for item in used if item.kind == "resultat"]:
        parts.append("**Calculs**\n" + "\n".join(f"- [{item.id}] {item.title} = {show(item.value, item.unit)} ({item.formula})" for item in calculations))
    documents: dict[str, list[Evidence]] = {}
    for item in used:
        if item.kind != "resultat":
            documents.setdefault(item.url, []).append(item)
    if documents:
        parts.append("**Sources**\n" + "\n".join(_document(url, items) for url, items in documents.items()))
    return "\n\n".join(parts)


def _used(answer: Answer) -> list[Evidence]:
    """Les preuves citées, puis les chiffres utilisés par les calculs cités. Chacune une seule fois."""
    names = list(answer.cited)
    for name in names:                       # la liste grandit pendant la boucle : un calcul peut en utiliser un autre
        names += [source for reference in answer.evidence[name].sources if (source := reference.split("_")[0]) not in names]
    return [answer.evidence[name] for name in dict.fromkeys(names)]


def _document(url: str, items: list[Evidence]) -> str:
    return "\n".join([f"- {items[0].metadata.get('document') or items[0].title} : {url}", *(f"  - {_line(item)}" for item in items)])


def _line(item: Evidence) -> str:
    detail = item.metadata.get("detail", "")
    if item.kind == "chiffre":               # le nom de l'entreprise est déjà sur la ligne du document
        title = item.title.removeprefix(f"{item.company}, ")
        return f"[{item.id}] {title} = {show(item.value, item.unit)}" + (f" ({detail})" if detail else "")
    return f"[{item.id}] {detail or item.title}"
