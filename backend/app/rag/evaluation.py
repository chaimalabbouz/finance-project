"""Mesure la recherche avec des questions dont on connaît la réponse.

Pour chaque question, les bons chunks sont trouvés dans Postgres (bonne entreprise et texte attendu).
Une question sans bon chunk dans la base est mise de côté : elle ne fausse pas le pourcentage.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .config import SearchSettings
from .database import fetch, run_async
from .retriever import FilingRetriever
from .search_graph import build_search_graph

QUESTIONS = Path(__file__).with_name("evaluation_questions.json")
MODES = {"sens": "sens seul", "mots": "mots-clés seuls", "hybride": "hybride (les deux)"}


def is_good(question: dict[str, Any], section: str | None, body: str) -> bool:
    return (re.search(question["content"], body, re.I) is not None
            and re.search(question.get("section", ""), section or "", re.I) is not None)


def load_questions(path: Path = QUESTIONS) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def good_chunks(questions: list[dict[str, Any]]) -> list[set[str]]:
    async def work(connection):
        found = []
        for question in questions:
            rows = await fetch(connection, "SELECT id, section, title, content FROM chunks WHERE metadata->>'cik' = :cik "
                                           "AND content ~* :pattern", cik=question["cik"], pattern=question["content"])
            found.append({str(row["id"]) for row in rows if is_good(question, row["section"], row["content"])})
        return found

    return run_async(work)


def evaluate(settings: SearchSettings, k: int = 10, questions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    questions = questions or load_questions()
    good = good_chunks(questions)
    usable = [(question, ids) for question, ids in zip(questions, good) if ids]
    scores: dict[str, Any] = {}
    details = []
    for mode in MODES:
        graph = build_search_graph(FilingRetriever.from_settings(settings, mode=mode, k=k))
        ranks = []
        started = time.perf_counter()
        for question, ids in usable:
            documents = graph.invoke({"question": question["question"]})["documents"]
            rank = next((i for i, document in enumerate(documents, 1) if document.id in ids), None)
            ranks.append(rank)
            if mode == "hybride":
                details.append({"question": question["question"], "rank": rank, "good_chunks": len(ids),
                                "first": documents[0].page_content.split("\n")[0]
                                if documents else None})
        total = len(ranks) or 1
        scores[mode] = {"top5": sum(rank is not None and rank <= 5 for rank in ranks) / total,
                        "top10": sum(rank is not None for rank in ranks) / total,
                        "mrr": sum(1 / rank for rank in ranks if rank) / total,
                        "seconds": (time.perf_counter() - started) / total}
    return {"scores": scores, "details": details, "usable": len(usable),
            "unusable": [question["question"] for question, ids in zip(questions, good) if not ids]}
