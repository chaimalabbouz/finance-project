"""Recherche en étapes avec LangGraph.

    comprendre la question → chercher → assez de résultats ? → fin
                                 ↑                 ↓ non
                                 └── élargir les filtres

L'agent de la prochaine phase pourra ajouter ses étapes (rédiger, vérifier) à ce graphe.
"""
from __future__ import annotations

import re
from typing import Any, TypedDict

from langchain_core.documents import Document
from langgraph.graph import END, START, StateGraph

from .companies import find_companies
from .retriever import FilingRetriever

QUARTERS = {"1": "Q1", "2": "Q2", "3": "Q3", "premier": "Q1", "deuxième": "Q2", "deuxieme": "Q2", "second": "Q2",
            "troisième": "Q3", "troisieme": "Q3", "first": "Q1", "third": "Q3"}
# Ordre dans lequel on retire les filtres. L'entreprise n'est jamais retirée.
RELAX_ORDER = ("fiscal_period", "form_type", "fiscal_year")


class SearchState(TypedDict, total=False):
    question: str
    k: int
    filters: dict[str, list[Any]]
    documents: list[Document]
    removed: list[str]


def understand(question: str) -> dict[str, list[Any]]:
    """Trouve dans la question l'entreprise, l'année, le trimestre et le type de document."""
    low = question.lower()
    filters: dict[str, list[Any]] = {}
    if companies := find_companies(question):
        filters["cik"] = companies
    if years := sorted({int(year) for year in re.findall(r"(?<![\d,.])20[12]\d(?![\d,.]\d|\d)", question)}):
        filters["fiscal_year"] = years
    quarters = re.findall(r"\b[qt]([1-3])\b", low)
    quarters += re.findall(r"\b(premier|deuxi[èe]me|second|troisi[èe]me|first|third) (?:trimestre|quarter)", low)
    if quarters:
        filters["fiscal_period"] = sorted({QUARTERS[quarter] for quarter in quarters})
    forms = {form.upper().replace(" ", "-") for form in re.findall(r"\b(10-?k|10-?q|8-?k)\b", low)}
    if forms:
        names = {form if "-" in form else f"{form[:-1]}-{form[-1]}" for form in forms}
        filters["form_type"] = sorted(names | ({"8-K/A"} if "8-K" in names else set()))
    return filters


def build_search_graph(retriever: FilingRetriever):
    def comprendre(state: SearchState) -> SearchState:
        return {"filters": understand(state["question"]), "removed": []}

    def chercher(state: SearchState) -> SearchState:
        search = retriever.model_copy(update={"filters": state["filters"], "k": state.get("k", retriever.k)})
        return {"documents": search.invoke(state["question"])}

    def elargir(state: SearchState) -> SearchState:
        name = next(name for name in RELAX_ORDER if name in state["filters"])
        return {"filters": {key: value for key, value in state["filters"].items() if key != name},
                "removed": [*state["removed"], name]}

    def suite(state: SearchState) -> str:
        enough = len(state["documents"]) >= state.get("k", retriever.k)
        return END if enough or not any(name in state["filters"] for name in RELAX_ORDER) else "elargir"

    graph = StateGraph(SearchState)
    graph.add_node("comprendre", comprendre)
    graph.add_node("chercher", chercher)
    graph.add_node("elargir", elargir)
    graph.add_edge(START, "comprendre")
    graph.add_edge("comprendre", "chercher")
    graph.add_conditional_edges("chercher", suite, ["elargir", END])
    graph.add_edge("elargir", "chercher")
    return graph.compile()
