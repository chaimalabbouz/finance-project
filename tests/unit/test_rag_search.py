"""Compréhension de la question, mots-clés et graphe LangGraph, sans Ollama ni Qdrant."""
import re

import pytest
from langchain_core.documents import Document

from app.rag.evaluation import load_questions
from app.rag.keywords import document_vector, english_words, query_vector, tokens
from app.rag.search_graph import build_search_graph, understand


@pytest.mark.parametrize(("question", "expected"), [
    ("Quel est le chiffre d'affaires d'Apple en 2023 ?", {"cik": ["0000320193"], "fiscal_year": [2023]}),
    ("Compare Microsoft et Google en 2022 et 2024", {"cik": ["0000789019", "0001652044"], "fiscal_year": [2022, 2024]}),
    ("JPMorgan au premier trimestre 2022", {"cik": ["0000019617"], "fiscal_year": [2022], "fiscal_period": ["Q1"]}),
    ("NVDA Q3 2024 10-Q", {"cik": ["0001045810"], "fiscal_year": [2024], "fiscal_period": ["Q3"], "form_type": ["10-Q"]}),
    ("Que dit le 8K d'Exxon ?", {"cik": ["0000034088"], "form_type": ["8-K", "8-K/A"]}),
    ("Quels sont les métadonnées ?", {}),
    ("montant de 2,023 dollars", {}),
])
def test_understand(question, expected):
    assert understand(question) == expected


def test_amounts_match_with_or_without_commas():
    assert tokens("Net sales $383,285") == ["net", "sale", "383285"]
    assert set(query_vector("383285").indices) <= set(document_vector("Total net sales | $383,285").indices)
    assert query_vector("le de la ?") is None


def test_french_words_are_translated():
    assert english_words("Quel est le bénéfice net ?") == "net income"
    assert "risk" in english_words("Quels sont les risques ?")


class FakeRetriever:
    """Ne trouve quelque chose que lorsque le filtre de trimestre est retiré."""
    k = 1

    def __init__(self, filters=None):
        self.filters = filters or {}

    def model_copy(self, update):
        return FakeRetriever(update["filters"])

    def invoke(self, question):
        return [] if "fiscal_period" in self.filters else [Document(page_content="trouvé")]


def test_graph_relaxes_filters_but_keeps_the_company():
    result = build_search_graph(FakeRetriever()).invoke({"question": "Apple Q2 2023"})
    assert result["removed"] == ["fiscal_period"]
    assert result["filters"] == {"cik": ["0000320193"], "fiscal_year": [2023]}
    assert result["documents"][0].page_content == "trouvé"


def test_evaluation_questions_are_valid():
    for question in load_questions():
        re.compile(question["content"])
        assert understand(question["question"]).get("cik") == [question["cik"]], question["question"]
