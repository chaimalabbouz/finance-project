"""Contrôle de la réponse finale, sans LLM : chaque numéro cité existe, et chaque chiffre est bien dans une preuve citée."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from .contracts import Evidence, ReponseFinale
from .errors import ToolInputError
from .evidence import EvidenceBook, references

SPACE = "\u00a0\u202f"          # espaces insécables utilisés en français
NUMBER = rf"\d{{1,3}}(?:[ {SPACE},.]\d{{3}})+(?!\d)(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
SCALE = {"thousand": 3, "millier": 3, "mille": 3, "million": 6, "milliard": 9, "billion": 9, "trillion": 12, "md": 9, "mds": 9, "bn": 9, "m": 6}
FIGURE = re.compile(rf"(?P<money>[$€]\s?)?(?<![\w.,])(?P<number>{NUMBER})[ {SPACE}-]?(?:(?P<percent>%|(?:percentage )?points?\b|pts?\b|percent\b)"
                    rf"|(?P<scale>{'|'.join(sorted(SCALE, key=len, reverse=True))})s?\b)?(?:[ {SPACE}]?(?P<currency>\$|€|USD|dollars?))?", re.I)
NOT_FIGURES = re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b|\b(?:10|8)-?[KQ]\b|https?://\S+", re.I)
LINK = re.compile(r"\[([^\]]+)\]\(https?://[^)]*\)|https?://\S+")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[^\sa-zà-ÿ])")
# Un document écrit « 1,234 » en millions, la réponse dit « 1,2 milliard » : on essaie les échelles habituelles.
DOCUMENT_SCALES = tuple(Decimal(10) ** power for power in (0, 3, 6, 9))
ASIDE = re.compile(r"\s*\([^()]*\)|,? (?:soit|c['’]est-à-dire|i\.e\.|that is),? .*?(?=[.!?;:](?:\s|$)|$)", re.I)
NEEDS_PROOF = ("complete", "partielle")
MIN_WORDS = 6                   # une phrase plus courte est un titre ou une liaison
# Dire ce qui manque ou quelle formule est utilisée ne demande pas de preuve.
PLACES = r"(?:documents?|base|données|dépôts?|rapports?|sources?|passages?|filings?|data|reports?)"
ABOUT_THE_ANSWER = re.compile("|".join([
    r"\bpas (?:été )?(?:trouv|publi|disponible|précis|expliqu)", r"\b(?:absente?s?|manque|introuvable)", r"\b(?:formule|calcul|défini|méthode)",
    r"\b(?:je|nous) (?:n['’]|ne )", r"\b(?:pas|aucune?)\b.*\b(?:dans|par) (?:les|la|ces|cette|mes|nos|ma) " + PLACES,
    rf"\b(?:ces|les|mes|nos|la|aucune?) {PLACES}\b[^,;]*\b(?:ne|n['’])", r"\baucune? (?:information|preuve|explication|cause|mention)",
    r"\bnot (?:found|available|disclosed|provided|included)", r"\b(?:missing|unavailable|formula|calculat|defined)",
    r"\bI (?:do not|don['’]t|cannot|can['’]t|could not|couldn['’]t|did not|didn['’]t)",
    rf"\b(?:not|no)\b.*\bin (?:the|these|our|my) (?:SEC )?{PLACES}", rf"\b(?:the|these) (?:SEC )?{PLACES} (?:do|does) not"]), re.I)


@dataclass(frozen=True)
class Problem:
    sentence: str
    reason: str
    figure: bool = True         # Faux pour une phrase sans chiffre : la retirer n'enlève aucune donnée


def clean(text: str) -> str:
    """Retire les liens écrits par le LLM et place les numéros avant le point : « 24 %. [R9] » devient « 24 % [R9]. »"""
    text = re.sub(r"(?<=\S)[ ]{2,}", " ", LINK.sub(lambda match: match[1] or "", text))
    return re.sub(r"([.!?])[ ]*((?:\[[PTCR]\d[^\]]*\][ ]*)+)(?=\s|$)", lambda match: f" {match[2].strip()}{match[1]} ", text).strip()


def sentences(text: str) -> list[list[str]]:
    """Les phrases de chaque ligne. Une ligne de tableau compte pour une phrase."""
    return [[line] if line.lstrip().startswith("|") else SENTENCE_END.split(line) for line in text.split("\n")]


def check(answer: ReponseFinale, book: EvidenceBook) -> list[Problem]:
    problems = []
    if answer.statut in NEEDS_PROOF and not references(answer.texte):
        problems.append(Problem("", "La réponse ne cite aucune preuve."))
    for sentence in (sentence for line in sentences(answer.texte) for sentence in line):
        reasons = check_sentence(sentence, book)
        problems += [Problem(sentence, reason) for reason in reasons]
        if not reasons and answer.statut in NEEDS_PROOF and is_unproven_claim(sentence):
            problems.append(Problem(sentence, "Cette phrase affirme quelque chose sans preuve : ajoute son numéro, ou retire-la.", figure=False))
    return problems


def is_unproven_claim(sentence: str) -> bool:
    """Une phrase qui affirme quelque chose sans citer de preuve. Un titre, une question ou l'annonce d'une liste n'affirment rien."""
    bare = sentence.strip().strip("*_ ")
    if references(sentence) or bare.startswith(("#", "|")) or bare.endswith((":", "?")) or ABOUT_THE_ANSWER.search(bare):
        return False
    return len(re.findall(r"[^\W\d_]{2,}", bare)) >= MIN_WORDS


def check_sentence(sentence: str, book: EvidenceBook) -> list[str]:
    names = references(sentence)
    unknown = [name for name in names if name.split("_")[0] not in book.items]
    reasons = [f"La preuve {name} n'existe pas." for name in unknown]
    proofs = with_sources((name for name in names if name not in unknown), book)
    for match in FIGURE.finditer(mask(sentence)):
        if not needs_check(match):
            continue
        text = match[0].strip()
        if not proofs:
            reasons.append(f"« {text} » n'a pas de preuve dans sa phrase.")
        elif not any(contains(item, match) for item in proofs):
            reasons.append(f"« {text} » n'est pas dans {', '.join(item.id for item in proofs)}.")
    return reasons


def mask(sentence: str) -> str:
    """Cache les numéros de preuve, les dates et les noms de documents, sans déplacer le reste."""
    return re.sub(rf"\[[PTCR]\d[^\]]*\]|{NOT_FIGURES.pattern}", lambda match: " " * len(match[0]), sentence, flags=re.I)


def with_sources(names: Iterable[str], book: EvidenceBook) -> list[Evidence]:
    """Une phrase qui cite un calcul peut aussi donner les chiffres utilisés par ce calcul."""
    found: dict[str, Evidence] = {}
    waiting = list(names)
    while waiting:
        try:
            item = book.get(waiting.pop(0))
        except ToolInputError:
            continue
        if item.id not in found:
            found[item.id] = item
            waiting += item.sources
    return list(found.values())


def needs_check(match: re.Match[str]) -> bool:
    """Un entier seul (une année, « 3 segments ») n'est pas contrôlé. Un montant, un pourcentage ou un nombre à virgule, oui."""
    return any(match[name] for name in ("money", "percent", "scale", "currency")) or not match["number"].isdigit()


def readings(text: str) -> list[tuple[Decimal, Decimal]]:
    """« 1,234 » vaut 1,234 en français et 1234 en anglais : on garde les deux lectures, avec leur précision."""
    compact = re.sub(rf"[ {SPACE}]", "", text)
    options = {compact.replace(",", ""), compact.replace(".", "").replace(",", ".")}
    values = [Decimal(option) for option in options if re.fullmatch(r"\d+(?:\.\d+)?", option)]
    return [(value, Decimal(1).scaleb(value.as_tuple().exponent)) for value in values]


def contains(item: Evidence, match: re.Match[str]) -> bool:
    if item.value is not None:
        return same_value(item.value, match)
    scales = (Decimal(1),) if match["percent"] else DOCUMENT_SCALES
    return any(abs(number * factor - value) <= margin for value, margin in amounts(match)
               for number in document_numbers(item.text) for factor in scales)


def same_value(target: Decimal, match: re.Match[str]) -> bool:
    targets = [target * 100] if match["percent"] else [target, target * 100]
    return any(abs(abs(target) - value) <= margin for value, margin in amounts(match) for target in targets)


def amounts(match: re.Match[str]) -> list[tuple[Decimal, Decimal]]:
    """Les lectures possibles d'un chiffre, avec la marge d'un arrondi au dernier chiffre écrit."""
    scale = Decimal(10) ** SCALE.get((match["scale"] or "").lower(), 0)
    return [(value * scale, step * scale * Decimal("0.51")) for value, step in readings(match["number"])]


def document_numbers(text: str) -> set[Decimal]:
    return {Decimal(number.replace(",", "")) for number in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def shorten(sentence: str, book: EvidenceBook) -> str:
    """Retire seulement la précision fausse, entre parenthèses ou après « soit ». Vide si le reste n'est pas prouvé non plus."""
    for aside in reversed(list(ASIDE.finditer(sentence))):
        kept = "".join(f" [{name}]" for name in references(aside[0]))
        shorter = sentence[:aside.start()] + kept + sentence[aside.end():]
        if len(check_sentence(shorter, book)) < len(check_sentence(sentence, book)):
            sentence = shorter
    return "" if check_sentence(sentence, book) or is_unproven_claim(sentence) else sentence


def remove(answer: ReponseFinale, problems: list[Problem], book: EvidenceBook) -> ReponseFinale:
    """Dernier recours, après une correction ratée : ce qui n'est pas prouvé est retiré."""
    wrong = {problem.sentence for problem in problems}
    lines = [(line, [kept for sentence in line if (kept := shorten(sentence, book) if sentence in wrong else sentence)])
             for line in sentences(answer.texte)]
    text = "\n".join(" ".join(kept) for line, kept in lines if kept or not line).strip()
    if answer.statut in NEEDS_PROOF and not references(text):
        return ReponseFinale(statut="introuvable", texte="Je n'ai pas de réponse assez sûre dans les documents.",
                             manque=[*answer.manque, "Les chiffres trouvés n'ont pas pu être vérifiés"])
    if text and not any(problem.figure for problem in problems):
        return answer.model_copy(update={"texte": text})
    return ReponseFinale(statut="partielle" if answer.statut == "complete" else answer.statut, texte=text or "Je n'ai pas de réponse vérifiée.",
                         manque=[*answer.manque, "Une partie de la réponse a été retirée, car sa preuve n'a pas pu être vérifiée"])
