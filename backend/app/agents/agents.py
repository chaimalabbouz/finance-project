"""Les trois agents. Ils partagent la même boucle LangChain (`create_agent`) et le même garde-fou ; seuls changent
les consignes, les outils et la forme du résultat.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from typing import Any, Generic, TypeVar
from uuid import uuid4

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse, ToolCallRequest, ToolRetryMiddleware, hook_config
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import AIMessage, AnyMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool

from .contracts import ReponseFinale, Resultat, Step
from .errors import CallLimitReached, ModelsUnavailable, ToolInputError
from .evidence import references
from .llm import Model, ModelChain, answer_of, estimate_tokens, written_text
from .session import AgentContext

log = logging.getLogger(__name__)
T = TypeVar("T", Resultat, ReponseFinale)
RECEIVED = "Résultat reçu."
CONCLUDE = "\n\nC'est ton dernier appel : les outils ne sont plus disponibles. Conclus maintenant avec les preuves que tu as, et dis ce qui manque."


class Guard(AgentMiddleware):
    """Autour de chaque appel : compte les appels LLM, choisit le modèle, évite les outils répétés et note tout."""

    def __init__(self, models: ModelChain, result_type: type[Resultat] | type[ReponseFinale]) -> None:
        super().__init__()
        self.models, self.result_type = models, result_type

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        """Une tâche vient d'être confiée : l'agent rend la main au graphe, et reprendra avec le résultat."""
        return {"jump_to": "end"} if runtime.context.handovers else None

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        context: AgentContext = request.runtime.context
        context.calls += 1
        if context.calls > context.max_calls:
            raise CallLimitReached(f"{context.agent} a utilisé ses {context.max_calls} appels")
        system = request.system_message.text
        if context.calls == context.max_calls or context.session.out_of_time:
            system += CONCLUDE
            request = request.override(tools=[])

        def is_conclusion(text: str) -> bool:
            names = references(text)
            return bool(names) and all(name.split("_")[0] in context.session.book.items for name in names)

        def ask(model: Model, messages: list[BaseMessage]) -> ModelResponse:
            try:
                response = handler(request.override(model=model.chat, system_message=messages[0], messages=messages[1:]))
            except Exception as exc:
                if not is_conclusion(text := written_text(exc)):
                    raise
                return self._conclude(text, messages)
            message = answer_of(response)
            if message and not message.tool_calls and is_conclusion(message.text):
                return self._conclude(message.text, messages)
            return response

        return self.models.call(context.agent, [SystemMessage(system), *request.messages], ask, context.session.calls.append)

    def _conclude(self, text: str, messages: list[BaseMessage]) -> ModelResponse:
        """Le modèle a écrit sa conclusion en texte, avec ses preuves, au lieu d'appeler l'outil final : on la garde."""
        result, name = self.result_type.from_text(text), self.result_type.__name__
        call = {"name": name, "args": result.model_dump(), "id": f"call_{uuid4().hex[:12]}"}
        read, written = estimate_tokens(messages), len(text) // 4
        answer = AIMessage("", tool_calls=[call], usage_metadata={
            "input_tokens": read, "output_tokens": written, "total_tokens": read + written})          # estimation : l'erreur ne les donne pas
        return ModelResponse(result=[answer, ToolMessage(RECEIVED, tool_call_id=call["id"], name=name)], structured_response=result)

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], ToolMessage]) -> ToolMessage:
        context: AgentContext = request.runtime.context
        name, arguments = request.tool_call["name"], request.tool_call["args"]
        step = Step(agent=context.agent, round=context.round, tool=name, arguments=arguments)
        if before := context.repeated(name, arguments, step):
            step.status, step.evidence = "repeated", before.evidence
            context.session.add_step(step)
            return self._reply(request, "Cet appel, ou presque le même, est déjà fait. Son résultat est plus haut"
                               f"{f' ({', '.join(before.evidence)})' if before.evidence else ''}. Cherche une autre idée, ou conclus.")
        started = time.perf_counter()
        try:
            message = handler(request)
            step.evidence = message.artifact or []
            if message.status == "error":           # arguments refusés par le schéma de l'outil
                step.status, step.detail = "refused", message.text[:300]
            return message
        except ToolInputError as exc:
            step.status, step.detail = "refused", str(exc)
            return self._reply(request, f"Demande refusée : {exc}")
        except ModelsUnavailable:
            step.status, step.detail = "failed", "aucun modèle LLM disponible"
            raise
        except Exception as exc:
            log.exception("L'outil %s a échoué", name)
            step.status, step.detail = "failed", f"{type(exc).__name__}: {str(exc)[:200]}"
            context.forget(step)
            return self._reply(request, "Panne technique de cet outil. Continue sans lui, et signale-le dans `manque`.")
        finally:
            step.seconds = time.perf_counter() - started
            if handover := context.handovers.get(request.tool_call["id"]):
                handover.step = step                # noté au journal quand l'agent aura fini
            else:
                context.session.add_step(step)

    @staticmethod
    def _reply(request: ToolCallRequest, text: str) -> ToolMessage:
        return ToolMessage(text, tool_call_id=request.tool_call["id"], name=request.tool_call["name"])


def is_outage(exc: Exception) -> bool:
    """Une panne passagère (réseau, base) mérite un nouvel essai. Une mauvaise demande ou un quota LLM, non."""
    return not isinstance(exc, (ToolInputError, ModelsUnavailable, CallLimitReached, TypeError, KeyError, AttributeError))


class Agent(Generic[T]):
    """Une boucle LLM → outils → LLM, qui se termine toujours par un objet `result_type`."""

    def __init__(self, name: str, prompt: str, tools: Sequence[BaseTool], result_type: type[T], models: ModelChain) -> None:
        self.name = name
        self.graph = create_agent(
            models.models[0].chat, tools, system_prompt=prompt, context_schema=AgentContext, name=name,
            response_format=ToolStrategy(result_type, tool_message_content=RECEIVED),
            middleware=[Guard(models, result_type), ToolRetryMiddleware(max_retries=2, retry_on=is_outage, on_failure="error", initial_delay=1)])

    def run(self, messages: list[AnyMessage], context: AgentContext) -> tuple[T | None, list[AnyMessage]]:
        """Rend le résultat et la conversation complète. Le résultat est None si l'agent attend celui d'un autre.
        Lève CallLimitReached si l'agent n'a pas su conclure.
        """
        # Chaque appel LLM peut être suivi d'un appel d'outils : le garde-fou arrête l'agent bien avant cette limite.
        state = self.graph.invoke({"messages": messages}, context=context, config={"recursion_limit": 4 * context.max_calls + 10})
        result = state.get("structured_response")
        if result is None and not context.handovers:
            raise CallLimitReached(f"{self.name} n'a pas conclu")
        return result, state["messages"]
