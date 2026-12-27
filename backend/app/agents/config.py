"""Réglages des agents. Chaque ligne `_env` peut être changée dans le fichier .env."""
from __future__ import annotations

from dataclasses import dataclass

from app.rag.config import _env

# L'ordre est l'ordre d'essai : si un modèle est en panne ou n'a plus de quota, le suivant prend le relais.
MODELS = ("google:gemini-flash-lite-latest,groq:openai/gpt-oss-120b,groq:qwen/qwen3.8-27b,"
          "groq:openai/gpt-oss-20b,cohere:command-a-03-2025")


@dataclass(frozen=True)
class ProviderLimits:
    key: str                  # nom de la clé dans .env, vide si le modèle tourne sur ce PC
    calls_per_minute: int
    max_input_tokens: int     # au-delà, le modèle n'est pas essayé
    tokens_per_minute: int


# Limites prudentes des offres gratuites, relevées le 25/12/2026. Elles changent : vérifie-les dans ton compte.
PROVIDERS = {
    "google": ProviderLimits("GOOGLE_API_KEY", 15, 200_000, 250_000),
    "groq": ProviderLimits("GROQ_API_KEY", 10, 5_500, 7_000),    # par modèle, réponse comprise
    "cohere": ProviderLimits("COHERE_API_KEY", 20, 100_000, 100_000),
    "ollama": ProviderLimits("", 1_000, 14_000, 10**9),          # sur ce PC, sans quota : seule la mémoire du modèle limite
}


@dataclass(frozen=True)
class AgentSettings:
    models: str = _env("RAG_LLM_MODELS", MODELS)
    rerank_model: str = _env("RAG_RERANK_MODEL", "rerank-v4.0-fast")
    google_api_key: str = _env("GOOGLE_API_KEY", "")
    groq_api_key: str = _env("GROQ_API_KEY", "")
    cohere_api_key: str = _env("COHERE_API_KEY", "")
    ollama_url: str = _env("RAG_OLLAMA_URL", "http://127.0.0.1:11434")

    # Temps, en secondes
    llm_timeout: float = 45
    rerank_timeout: float = 15
    question_timeout: float = 240     # après ce délai, les agents concluent avec ce qu'ils ont
    local_llm_timeout: float = 900    # sans carte graphique, un modèle met longtemps à lire avant son premier mot
    local_question_timeout: float = 1800
    short_wait: float = 5             # on attend le meilleur modèle jusque-là, plutôt que de passer au suivant
    max_wait: float = 30              # attente la plus longue pour qu'un modèle redevienne libre
    first_pause: float = 2            # pause avant un nouvel essai, doublée à chaque fois
    retries: int = 2                  # nouveaux essais sur le même modèle avant de passer au suivant

    # Nombre d'appels LLM par question : 4 + 1 correction pour l'orchestrateur, puis un nombre par tour pour chaque agent.
    # Le dernier appel sert à conclure. L'agent de recherche lance plusieurs recherches par appel, donc il lui en faut moins.
    orchestrator_calls: int = 4
    analysis_calls: tuple[int, ...] = (6, 3)
    search_calls: tuple[int, ...] = (4, 3)
    answer_tokens: int = 2048
    local_context: int = 16_384       # tokens lus et écrits par un modèle local. Plus grand : plus de RAM

    # Recherche
    candidates: int = 40
    passages: int = 6
    tables: int = 3

    @property
    def local(self) -> bool:
        """Le premier modèle tourne sur ce PC : plus de temps par question, et un seul agent à la fois."""
        return self.models.strip().startswith("ollama:")

    @property
    def time_limit(self) -> float:
        return self.local_question_timeout if self.local else self.question_timeout

    def api_key(self, provider: str) -> str:
        return getattr(self, PROVIDERS[provider].key.lower())

    def ready(self, provider: str) -> bool:
        return not PROVIDERS[provider].key or bool(self.api_key(provider))
