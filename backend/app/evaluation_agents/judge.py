"""Branche Ragas sur nos modèles : le juge passe par la même chaîne de modèles que les agents, et Ollama fait les vecteurs.

Les relances, délais et relais entre modèles restent dans app.agents.llm. Ici on vérifie seulement que le juge rend
bien le JSON demandé par Ragas, et on lui renvoie son erreur s'il se trompe.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Callable
from typing import Any, TypeVar

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")     # Ragas n'envoie pas de statistiques d'utilisation

from langchain_core.embeddings import Embeddings  # noqa: E402
from pydantic import BaseModel, ValidationError  # noqa: E402
from ragas.embeddings.base import BaseRagasEmbedding  # noqa: E402
from ragas.llms.base import InstructorBaseRagasLLM  # noqa: E402

from app.agents.contracts import LLMCall  # noqa: E402
from app.agents.errors import ModelsUnavailable  # noqa: E402

Output = TypeVar("Output", bound=BaseModel)
Ask = Callable[[str, Callable[[LLMCall], None]], str]      # le texte et la fonction qui compte les appels ; rend la réponse
ATTEMPTS = 3
# Les agents répondent d'abord avec Gemini. Le juge commence par d'autres modèles, pour ne pas se noter lui-même.
JUDGE_MODELS = "groq:openai/gpt-oss-120b,groq:qwen/qwen3.8-27b,cohere:command-a-03-2025,google:gemini-flash-lite-latest"
JUDGE_WAIT = 90         # personne n'attend devant l'écran : mieux vaut patienter qu'arrêter la campagne


class JudgeUnavailable(BaseException):
    """Plus aucun modèle ne répond (quota ou réseau).

    Hérite de BaseException, car certaines métriques Ragas attrapent Exception et relanceraient l'appel en boucle.
    """


class JudgeLLM(InstructorBaseRagasLLM):
    def __init__(self, ask: Ask) -> None:
        self.ask = ask
        self.calls: list[LLMCall] = []

    def generate(self, prompt: str, response_model: type[Output]) -> Output:
        request, problem = prompt, ""
        for _ in range(ATTEMPTS):
            try:
                text = self.ask(request, self.calls.append)
            except ModelsUnavailable as exc:
                raise JudgeUnavailable(str(exc)[:300]) from exc
            try:
                return response_model.model_validate(_read_json(text, response_model))
            except (ValidationError, ValueError) as exc:
                problem = str(exc)[:500]
                request = (f"{prompt}\n\nYour previous answer was rejected: {problem}\n"
                           "Return only one valid JSON object that follows the schema.")
        raise ValueError(f"le juge n'a pas rendu le JSON demandé après {ATTEMPTS} essais : {problem}")

    async def agenerate(self, prompt: str, response_model: type[Output]) -> Output:
        return await asyncio.to_thread(self.generate, prompt, response_model)

    @property
    def models(self) -> list[str]:
        return sorted({call.model for call in self.calls if call.status == "ok"})


def _read_json(text: str, response_model: type[BaseModel]) -> dict[str, Any]:
    """Enlève le raisonnement et les balises autour du JSON.

    Ragas attend parfois le texte "1" là où beaucoup de modèles écrivent le nombre 1 : on accepte les deux.
    """
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    data = json.loads(text[start:end + 1])
    for name, field in response_model.model_json_schema().get("properties", {}).items():
        if type(data.get(name)) is int and str(data[name]) in field.get("enum", []):
            data[name] = str(data[name])
    return data


class LocalEmbeddings(BaseRagasEmbedding):
    """Les vecteurs du projet (Ollama), au format attendu par Ragas. Gratuit et sans quota."""

    def __init__(self, embeddings: Embeddings) -> None:
        super().__init__()
        self.embeddings = embeddings

    def embed_text(self, text: str, **_: Any) -> list[float]:
        return self.embeddings.embed_query(text)

    async def aembed_text(self, text: str, **_: Any) -> list[float]:
        return await asyncio.to_thread(self.embed_text, text)


def build_judge() -> tuple[JudgeLLM, LocalEmbeddings]:
    """Le juge réel. L'ordre des modèles se change avec RAG_JUDGE_MODELS dans .env."""
    from app.agents.config import AgentSettings
    from app.agents.llm import ModelChain
    from app.rag.config import SearchSettings
    from app.rag.embeddings import build_embeddings

    search = SearchSettings()       # charge aussi le fichier .env
    chain = ModelChain.from_settings(AgentSettings(models=os.environ.get("RAG_JUDGE_MODELS") or JUDGE_MODELS, max_wait=JUDGE_WAIT))
    return JudgeLLM(lambda prompt, record: chain.ask_text("juge", prompt, record)), LocalEmbeddings(build_embeddings(search))
