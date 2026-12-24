"""Embeddings locaux avec Ollama, à travers LangChain."""
from __future__ import annotations

from langchain_ollama import OllamaEmbeddings

from .config import SearchSettings

# Qwen3-Embedding attend une consigne en anglais devant la question, et rien devant les documents.
# Source : https://huggingface.co/Qwen/Qwen3-Embedding-0.6B
TASK = ("Given a question about a company, possibly in French, retrieve passages and tables from "
        "SEC filings (10-K, 10-Q, 8-K) that answer the question")


class FilingEmbeddings(OllamaEmbeddings):
    """Le même modèle pour les documents et les questions, avec la consigne pour les questions."""

    def embed_query(self, text: str) -> list[float]:
        if self.model.startswith("qwen3-embedding"):
            text = f"Instruct: {TASK}\nQuery:{text}"
        return self.embed_documents([text])[0]


def build_embeddings(settings: SearchSettings) -> FilingEmbeddings:
    return FilingEmbeddings(model=settings.embedding_model, base_url=settings.ollama_url,
                            num_ctx=settings.context_tokens, keep_alive=1800)
