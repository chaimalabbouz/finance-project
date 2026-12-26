"""ChatCohere, avec la description complète des outils.

langchain-cohere 0.6.0 envoie tool_choice="any" tel quel alors que l'API attend REQUIRED ou NONE, et il oublie le contenu des listes
et des objets : https://docs.cohere.com/reference/chat
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_cohere import ChatCohere
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool

TOOL_CHOICES = {"any": "REQUIRED", "required": "REQUIRED", "none": "NONE"}
# Limites que Cohere ne sait pas toutes lire. Pydantic les vérifie de toute façon quand l'outil est appelé.
IGNORED = {"minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum", "default", "title"}


def simplify(schema: Any) -> Any:
    """Retire les limites du schéma. Un paramètre peut s'appeler « title » : les noms de paramètres ne sont pas touchés."""
    if isinstance(schema, list):
        return [simplify(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    return {key: {name: simplify(value) for name, value in item.items()} if key == "properties" else simplify(item)
            for key, item in schema.items() if key not in IGNORED}


class CohereChat(ChatCohere):
    def bind_tools(self, tools: Sequence[Any], *, tool_choice: str | None = None, **options: Any) -> Runnable:
        described = [convert_to_openai_tool(tool) for tool in tools]
        for tool in described:
            tool["function"]["parameters"] = simplify(tool["function"]["parameters"])
        if choice := TOOL_CHOICES.get(tool_choice or ""):
            options["tool_choice"] = choice
        return self.bind(tools=described, **options)
