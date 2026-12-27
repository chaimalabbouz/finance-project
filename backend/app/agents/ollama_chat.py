"""ChatOllama, avec une réponse toujours faite d'un appel d'outil.

Ollama ne sait pas obliger un modèle à appeler un outil. Un petit modèle écrit parfois du texte à la place, ou un appel mal formé
qu'Ollama refuse. Dans ces deux cas, on lui redemande la même chose avec un schéma JSON à remplir, qu'Ollama l'oblige à suivre :
https://docs.ollama.com/capabilities/structured-outputs
"""
from __future__ import annotations

import json
import logging
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_ollama import ChatOllama
from ollama import ResponseError

from .evidence import references

log = logging.getLogger(__name__)
REMINDER = ("Ta réponse n'est pas un appel d'outil lisible. Choisis un seul outil de ta liste et donne son nom dans `name` et ses arguments dans "
            "`arguments`. Si ta réponse est prête, choisis {last} et mets-la dedans.")


class OllamaChat(ChatOllama):
    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, **options: Any) -> ChatResult:
        tools = options.get("tools")
        try:
            result = super()._generate(messages, stop, run_manager, **options)
        except ResponseError as exc:
            if not tools or "syntax error" not in exc.error.lower():        # « XML syntax error » : l'appel d'outil est mal écrit
                raise
            result = ChatResult(generations=[ChatGeneration(message=AIMessage(""))])
        first = result.generations[0].message
        # Un texte avec ses preuves est déjà une conclusion : le garde-fou des agents sait la lire.
        if not tools or first.tool_calls or references(first.text):
            return result
        reminder = HumanMessage(REMINDER.format(last=tools[-1]["function"]["name"]))
        asked = [*messages, *([AIMessage(first.text)] if first.text.strip() else []), reminder]
        second = super()._generate(asked, stop, run_manager, **options, format=one_call(tools)).generations[0].message
        answer = AIMessage("", tool_calls=read_call(second.text), usage_metadata=add_usage(first, second))
        return ChatResult(generations=[ChatGeneration(message=answer)])


def one_call(tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Le schéma d'un appel à un des outils. Les types partagés ($defs) remontent à la racine, là où leurs liens les cherchent."""
    shared: dict[str, Any] = {}
    choices = []
    for tool in tools:
        parameters = dict(tool["function"]["parameters"])
        shared.update(parameters.pop("$defs", {}))
        choices.append({"type": "object", "required": ["name", "arguments"],
                        "properties": {"name": {"const": tool["function"]["name"]}, "arguments": parameters}})
    return {"anyOf": choices, **({"$defs": shared} if shared else {})}


def read_call(text: str) -> list[dict[str, Any]]:
    """Vide si la réponse a été coupée : l'appel sera refait par `ModelChain`."""
    try:
        call = json.loads(text)
        return [{"name": call["name"], "args": call["arguments"], "id": f"call_{uuid4().hex[:12]}"}]
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("Ollama n'a pas rendu un appel d'outil lisible")
        return []


def add_usage(*messages: AIMessage) -> dict[str, int]:
    known = [message.usage_metadata for message in messages if message.usage_metadata]
    return {name: sum(usage[name] for usage in known) for name in ("input_tokens", "output_tokens", "total_tokens")}
