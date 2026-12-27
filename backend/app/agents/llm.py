"""Les modèles LLM : délais, nouveaux essais, pauses et passage au modèle suivant.

    modèle libre ? → appel → réponse utilisable ? → fini
         │                        │ erreur passagère : pause, puis nouvel essai
         │                        │ quota, clé ou modèle refusé : ce modèle est mis de côté un moment
         └── non : modèle suivant, ou attente s'ils sont tous occupés
"""
from __future__ import annotations

import logging
import re
import time
from base64 import urlsafe_b64decode
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from random import uniform
from threading import Lock
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately

from .config import PROVIDERS, AgentSettings
from .contracts import LLMCall
from .errors import ModelsUnavailable

log = logging.getLogger(__name__)
TOOLS_TOKENS = 1500           # place prise par la description des outils
GEMINI_SIGNATURES = "__gemini_function_call_thought_signatures__"
NO_SIGNATURE = urlsafe_b64decode("skip_thought_signature_validator")
DAY_PAUSE, REFUSED_PAUSE, BUSY_PAUSE = 3600, 3600, 30


class UnusableAnswer(RuntimeError):
    """Le modèle a répondu, mais sans rien d'utilisable : réponse vide ou texte à la place d'un appel d'outil."""


@dataclass(frozen=True)
class Failure:
    reason: str
    pause: float = 0          # secondes pendant lesquelles ce modèle est mis de côté
    again: bool = False       # ce modèle peut-il encore servir pour cet appel ?


@dataclass
class Model:
    provider: str
    name: str
    chat: BaseChatModel
    calls_per_minute: int
    max_input_tokens: int
    tokens_per_minute: int
    paused_until: float = 0
    _recent: deque[tuple[float, LLMCall]] = field(default_factory=deque)      # appels de la dernière minute
    _lock: Lock = field(default_factory=Lock)

    def wait(self, tokens: int) -> float:
        """Secondes avant de pouvoir envoyer `tokens` à ce modèle. Zéro : il est libre."""
        with self._lock:
            now = time.monotonic()
            while self._recent and now - self._recent[0][0] >= 60:
                self._recent.popleft()
            free_at, calls = now, len(self._recent)
            used = sum(call.input_tokens + call.output_tokens for _, call in self._recent)
            for started, call in self._recent:            # les plus vieux appels libèrent leur place en premier
                if calls < self.calls_per_minute and used + tokens <= self.tokens_per_minute:
                    break
                free_at, calls, used = started + 60, calls - 1, used - call.input_tokens - call.output_tokens
            return max(free_at, self.paused_until) - now

    def started(self, call: LLMCall) -> None:
        with self._lock:
            self._recent.append((time.monotonic(), call))

    def pause(self, seconds: float) -> None:
        with self._lock:
            self.paused_until = max(self.paused_until, time.monotonic() + seconds)


def build_chat(provider: str, name: str, settings: AgentSettings) -> BaseChatModel:
    """Les nouveaux essais automatiques des bibliothèques sont coupés : `ModelChain` s'en occupe."""
    timeout, limit = settings.llm_timeout, settings.answer_tokens
    if provider == "ollama":
        from .ollama_chat import OllamaChat

        # Sans raisonnement : il multiplie le temps d'attente. Le modèle reste 30 minutes en mémoire entre deux questions.
        return OllamaChat(model=name, base_url=settings.ollama_url, reasoning=False, temperature=0, num_ctx=settings.local_context,
                          num_predict=limit, keep_alive=1800, client_kwargs={"timeout": settings.local_llm_timeout})
    key = settings.api_key(provider)
    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=name, google_api_key=key, timeout=timeout, max_retries=1, max_output_tokens=2 * limit)
    if provider == "groq":
        from langchain_groq import ChatGroq

        # Les modèles qui raisonnent peuvent dépenser toute leur limite avant d'écrire : on limite ce raisonnement.
        options = {"reasoning_effort": "low"} if "gpt-oss" in name else {"reasoning_effort": "none"} if "qwen3" in name else {}
        return ChatGroq(model=name, api_key=key, timeout=timeout, max_retries=0, max_tokens=limit, temperature=0, **options)
    if provider == "cohere":
        from .cohere_chat import CohereChat

        return CohereChat(model=name, cohere_api_key=key, timeout_seconds=timeout, temperature=0)
    raise ValueError(f"Fournisseur inconnu dans RAG_LLM_MODELS : {provider}. Choix : {', '.join(PROVIDERS)}")


def load_models(settings: AgentSettings) -> list[Model]:
    """Les modèles de RAG_LLM_MODELS dont la clé est dans .env, dans l'ordre. Un modèle Ollama n'a pas besoin de clé."""
    models = []
    for entry in filter(None, (part.strip() for part in settings.models.split(","))):
        provider, _, name = entry.partition(":")
        if provider not in PROVIDERS:
            raise ValueError(f"RAG_LLM_MODELS : « {entry} » doit s'écrire fournisseur:modèle, avec {', '.join(PROVIDERS)}.")
        if settings.ready(provider):
            limits = PROVIDERS[provider]
            models.append(Model(provider, name, build_chat(provider, name, settings), limits.calls_per_minute, limits.max_input_tokens,
                                limits.tokens_per_minute))
    if not models:
        raise ValueError("Aucune clé LLM trouvée dans .env. Il en faut une parmi : "
                         f"{', '.join(item.key for item in PROVIDERS.values() if item.key)}. Ou un modèle local : RAG_LLM_MODELS=ollama:qwen3.5:4b")
    return models


def answer_of(response: Any) -> AIMessage | None:
    messages = getattr(response, "result", [response])
    return next((message for message in messages if isinstance(message, AIMessage)), None)


def check_tool_call(response: Any) -> None:
    """Tous nos agents répondent par un appel d'outil, même pour conclure."""
    message = answer_of(response)
    if message is None or not message.tool_calls:
        raise UnusableAnswer("réponse sans appel d'outil")


def check_text(response: Any) -> None:
    message = answer_of(response)
    if message is None or not message.text.strip():
        raise UnusableAnswer("réponse vide")


def count_tokens(call: LLMCall, response: Any) -> None:
    usage = getattr(answer_of(response), "usage_metadata", None) or {}
    call.input_tokens, call.output_tokens = usage.get("input_tokens", 0), usage.get("output_tokens", 0)


def written_text(exc: Exception) -> str:
    """Groq refuse une réponse écrite en texte au lieu d'un appel d'outil, mais la rend dans son message d'erreur."""
    for error in causes(exc):
        body = getattr(error, "body", None)
        detail = body.get("error") if isinstance(body, dict) else None
        if isinstance(detail, dict) and detail.get("failed_generation"):
            return str(detail["failed_generation"])
    return ""


def estimate_tokens(messages: list[BaseMessage]) -> int:
    return count_tokens_approximately(messages) + TOOLS_TOKENS


class ModelChain:
    def __init__(self, models: Sequence[Model], settings: AgentSettings, sleep: Callable[[float], None] = time.sleep) -> None:
        self.models, self.settings, self.sleep = list(models), settings, sleep
        self._current = self.models[0] if self.models else None

    @classmethod
    def from_settings(cls, settings: AgentSettings) -> ModelChain:
        return cls(load_models(settings), settings)

    def call(self, agent: str, messages: list[BaseMessage], ask: Callable[[Model, list[BaseMessage]], Any],
             record: Callable[[LLMCall], None], check: Callable[[Any], None] = check_tool_call) -> Any:
        """Appelle `ask` avec le premier modèle qui répond bien. `ask` rend une réponse de LangChain, `check` la refuse au besoin."""
        tried: dict[int, int] = {}          # nombre d'essais par modèle
        last_reason = "aucun modèle n'accepte une question aussi longue"
        while True:
            ready = [(model, fitted) for model in self.models
                     if tried.get(id(model), 0) <= self.settings.retries and (fitted := fit(messages, model.max_input_tokens))]
            if not ready:
                raise ModelsUnavailable(f"Aucun modèle LLM n'a répondu. Dernière cause : {last_reason}")
            waits = [model.wait(estimate_tokens(fitted)) for model, fitted in ready]
            chosen = next((i for i, delay in enumerate(waits) if delay <= self.settings.short_wait), waits.index(min(waits)))
            (model, fitted), delay = ready[chosen], waits[chosen]
            if delay > 0:
                if delay > self.settings.max_wait:
                    raise ModelsUnavailable(f"Tous les modèles LLM sont en pause (quota ou panne). Dernière cause : {last_reason}")
                self.sleep(delay)
            tried[id(model)] = tried.get(id(model), 0) + 1
            self._announce(model, last_reason if tried.keys() - {id(model)} else "limite par minute atteinte")
            started = time.perf_counter()
            call = LLMCall(agent=agent, provider=model.provider, model=model.name)
            # L'estimation compte tout de suite, pour l'autre agent qui travaille en même temps.
            reserved = call.model_copy(update={"input_tokens": estimate_tokens(fitted)})
            model.started(reserved)
            try:
                response = ask(model, sign_foreign_calls(fitted) if model.provider == "google" else fitted)
                count_tokens(call, response)
                if call.input_tokens:
                    reserved.input_tokens, reserved.output_tokens = call.input_tokens, call.output_tokens
                check(response)
                return response
            except Exception as exc:
                failure = diagnose(exc)
                call.status = last_reason = failure.reason
                log.warning("%s:%s, essai %s : %s (%s)", model.provider, model.name, tried[id(model)], failure.reason, service_message(exc)[:300])
                self._react(model, failure, tried)
            finally:
                call.seconds = time.perf_counter() - started
                record(call)

    def ask_text(self, agent: str, prompt: str, record: Callable[[LLMCall], None] = lambda call: None) -> str:
        """Une question simple, sans outil : rend le texte de la réponse."""
        response = self.call(agent, [HumanMessage(prompt)], lambda model, messages: model.chat.invoke(messages), record, check_text)
        return response.text

    def _announce(self, model: Model, reason: str) -> None:
        """Une ligne pour l'utilisateur quand un autre modèle prend le relais. Les détails restent dans le journal."""
        previous, self._current = self._current, model
        if model is not previous and model is not self.models[0]:
            line = f"{previous.name} : {reason}. {model.name} prend le relais."
            log.info(line, extra={"short": line})

    def _react(self, model: Model, failure: Failure, tried: dict[int, int]) -> None:
        if not failure.again:
            tried[id(model)] = self.settings.retries + 1
        if failure.pause:
            model.pause(failure.pause)               # les autres modèles prennent le relais pendant ce temps
        elif failure.again and tried[id(model)] <= self.settings.retries:
            self.sleep(self.settings.first_pause * 2 ** (tried[id(model)] - 1) * uniform(0.8, 1.2))
        elif failure.again:
            model.pause(BUSY_PAUSE)


def fit(messages: list[BaseMessage], limit: int) -> list[BaseMessage] | None:
    """Raccourcit les vieux résultats d'outils pour un modèle à petite limite, jamais ceux que l'agent n'a pas encore lus.
    None : même ainsi, c'est trop long pour ce modèle.
    """
    room, messages = limit - TOOLS_TOKENS, list(messages)
    last_call = max((i for i, message in enumerate(messages) if isinstance(message, AIMessage)), default=0)
    old_results = [i for i, message in enumerate(messages[:last_call]) if isinstance(message, ToolMessage) and len(message.text) > 400]
    while count_tokens_approximately(messages) > room:
        if not old_results:
            return None
        index = old_results.pop(0)
        messages[index] = messages[index].model_copy(update={"content": f"{messages[index].text[:300]}… (résultat raccourci)"})
    return messages


def sign_foreign_calls(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Gemini signe ses appels d'outils et refuse une conversation où il en manque. Quand un autre modèle a fait un appel,
    on met la valeur prévue par Google pour ce cas : https://ai.google.dev/gemini-api/docs/thought-signatures
    """
    signed = []
    for message in messages:
        if isinstance(message, AIMessage) and message.tool_calls and GEMINI_SIGNATURES not in message.additional_kwargs:
            signatures = {call["id"]: NO_SIGNATURE for call in message.tool_calls}
            message = message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, GEMINI_SIGNATURES: signatures}})
        signed.append(message)
    return signed


def causes(exc: BaseException | None) -> list[BaseException]:
    chain: list[BaseException] = []
    while exc is not None and exc not in chain:
        chain.append(exc)
        exc = exc.__cause__ or exc.__context__
    return chain


def service_message(exc: Exception) -> str:
    """La phrase utile écrite par le service, sans les en-têtes techniques."""
    for error in causes(exc):
        body = getattr(error, "body", None)
        if isinstance(body, dict):
            detail = body.get("error") if isinstance(body.get("error"), dict) else body
            return str(detail.get("message") or detail)
    return str(exc)


def diagnose(exc: Exception) -> Failure:
    chain = causes(exc)
    codes = (getattr(error, name, None) for error in chain for name in ("status_code", "code"))
    status = next((code for code in codes if isinstance(code, int)), None)
    text = " ".join(str(error) for error in chain)
    if isinstance(exc, UnusableAnswer):
        return Failure(str(exc), again=True)
    if status == 429:
        if re.search(r"per ?day|daily|per ?month|\b(?:TPD|RPD)\b|1000 API calls", text, re.I):
            return Failure("quota du jour ou du mois atteint", DAY_PAUSE)
        return Failure("limite par minute atteinte", retry_after(chain, text), again=True)
    if status in (401, 403) or "API key not valid" in text:
        return Failure("clé refusée", REFUSED_PAUSE)
    if status == 404:
        return Failure("modèle introuvable", REFUSED_PAUSE)
    if status is None and "ollama" in text.lower() and any(isinstance(error, ConnectionError) for error in chain):
        return Failure("Ollama n'est pas démarré", BUSY_PAUSE)
    if status == 413 or "context_length" in text:
        return Failure("question trop longue pour ce modèle")
    if written_text(exc):
        return Failure("réponse sans appel d'outil", again=True)
    if status in (400, 422):
        return Failure("demande refusée par ce modèle")
    if status is None and any("timeout" in type(error).__name__.lower() for error in chain):
        return Failure("délai dépassé", again=True)
    return Failure(f"panne du service ({status or type(exc).__name__})", again=True)


def retry_after(chain: list[BaseException], text: str) -> float:
    """Le délai demandé par le service, dans l'en-tête ou dans le message. 60 secondes s'il ne dit rien."""
    for error in chain:
        headers = getattr(getattr(error, "response", None), "headers", None) or getattr(error, "headers", None) or {}
        value = {str(key).lower(): item for key, item in dict(headers).items()}.get("retry-after")
        if value and re.fullmatch(r"\d+(?:\.\d+)?", str(value)):
            return float(value) + 0.5
    if match := re.search(r"(?:retry(?:Delay)?['\"]?:?|try again in)\D{0,8}(?:(\d+)m)?(\d+(?:\.\d+)?)s", text, re.I):
        return int(match[1] or 0) * 60 + float(match[2]) + 0.5
    return 60
