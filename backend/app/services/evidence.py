"""Prépare la réponse des agents pour l'écran : le texte, les preuves utiles et leur document. Aucun nom technique ne sort d'ici."""
from __future__ import annotations

import logging
import re

from app.agents.contracts import Answer, Evidence
from app.agents.database import Database
from app.agents.formatting import show
from app.api.schemas.chat import DocumentLink, EvidenceItem, FigureEvidence, PassageEvidence, ResultEvidence, TableEvidence

from .documents import Place, Places, locate, table_lines

log = logging.getLogger(__name__)
DATES = re.compile(r"\b(?:du \d\d/\d\d/\d{4} )?au \d\d/\d\d/\d{4}")
# Les agents ne doivent pas parler d'eux-mêmes, mais un message de secours ou un LLM le fait parfois.
INTERNAL_WORDS = [(re.compile(pattern, re.I), text) for pattern, text in (
    (r"L['’]agent s['’]est arrêté avant de conclure\. Voici ce que ses outils ont trouvé, sans analyse",
     "La recherche s'est arrêtée avant la fin. Voici ce qui a été trouvé, sans analyse"),
    (r"\b(?:l['’])?agent_recherche\b|\bl['’]agent de recherche\b", "la recherche"),
    (r"\b(?:l['’])?agent_analyse\b|\bl['’]agent d['’]analyse\b", "l'analyse"),
    (r"\bl['’]orchestrateur\b", "l'assistant"),
    (r"\bhybrid_search\b|\blire_autour\b", "la recherche dans les documents"),
    (r"\bchercher_tableau\b", "la recherche d'un tableau"),
    (r"\bchercher_chiffres\b|\bvoir_disponible\b", "la lecture des chiffres officiels"),
    (r"\bcalculer\b(?=\(|`)|(?<=`)calculer\b", "le calcul"),
    (r"\bouvrir_skill\b", "la consultation de la méthode"),
)]


def public_text(text: str) -> str:
    for pattern, replacement in INTERNAL_WORDS:
        text = pattern.sub(lambda match, new=replacement: new[0].upper() + new[1:] if match[0][0].isupper() else new, text)
    return text


def useful_evidence(answer: Answer) -> list[Evidence]:
    """Les preuves citées, puis celles utilisées par les calculs cités. Chacune une seule fois."""
    names = list(answer.cited)
    for name in names:                       # la liste grandit pendant la boucle : un calcul peut en utiliser un autre
        if item := answer.evidence.get(name):
            names += [source for source in source_ids(item) if source not in names]
    return [answer.evidence[name] for name in dict.fromkeys(names) if name in answer.evidence]


def source_ids(item: Evidence) -> list[str]:
    """« T1_3_2 » devient « T1 ». La case exacte reste dans la formule."""
    return list(dict.fromkeys(source.split("_")[0] for source in item.sources))


def public_evidence(answer: Answer, database: Database) -> list[EvidenceItem]:
    items = useful_evidence(answer)
    try:
        places = locate(database, [item.metadata["chunk_id"] for item in items if "chunk_id" in item.metadata],
                        [item.url for item in items])
    except Exception:                        # la réponse reste utile : le lien vers sec.gov suffit
        log.exception("La place des preuves n'a pas été trouvée")
        places = Places()
    return [convert(item, places) for item in items]


def convert(item: Evidence, places: Places) -> EvidenceItem:
    place = places.chunks.get(item.metadata.get("chunk_id", ""))
    common = {"id": item.id, "title": item.title, "company": item.company, "period": item.period, "document": link(item, place, places)}
    if item.kind == "passage":
        return PassageEvidence(**common, section=section(item, place), text=item.text.partition("\n")[2])
    if item.kind == "tableau":
        return TableEvidence(**common, section=section(item, place), lines=table_lines(item.metadata["content"]))
    value = {"value": f"{item.value:f}", "unit": item.unit, "display": show(item.value, item.unit)}
    if item.kind == "chiffre":
        dates = DATES.search(item.text)
        detail = ", ".join(part for part in (dates[0] if dates else "", item.metadata.get("detail", "")) if part)
        return FigureEvidence(**common, **value, detail=detail)
    return ResultEvidence(**common, **value, formula=item.formula, sources=source_ids(item))


def section(item: Evidence, place: Place | None) -> str | None:
    return place.section if place else item.metadata.get("detail") or None


def link(item: Evidence, place: Place | None, places: Places) -> DocumentLink | None:
    if item.kind == "resultat":
        return None
    return DocumentLink(id=place.document_id if place else places.documents.get(item.url), position=place.position if place else None,
                        name=item.metadata.get("document") or item.title, url=item.url)
