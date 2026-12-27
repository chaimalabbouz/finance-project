"""Les modèles locaux d'Ollama, sans Ollama : réglages, appel d'outil forcé et pannes."""
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_ollama import ChatOllama
from ollama import ResponseError

from app.agents.llm import build_chat, diagnose, load_models
from app.agents.ollama_chat import OllamaChat, one_call
from app.agents.testing import SETTINGS, build_toolbox

LOCAL = replace(SETTINGS, models="ollama:qwen3.5:4b")
USAGE = {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}


@pytest.fixture
def ollama(monkeypatch):
    """Rend les réponses données, dans l'ordre, et garde ce qui a été demandé."""
    answers, asked = [], []

    def stream(self, messages, stop=None, **options):
        asked.append((messages, options))
        if isinstance(answer := answers.pop(0), Exception):
            raise answer
        yield ChatGenerationChunk(message=answer)

    monkeypatch.setattr(ChatOllama, "_iterate_over_stream", stream)
    return answers, asked


def ask():
    chat = build_chat("ollama", "qwen3.5:4b", LOCAL)
    return chat.bind_tools(build_toolbox().select("chercher_chiffres", "calculer")).invoke([HumanMessage("Revenu d'Apple ?")])


def written(text):
    return AIMessageChunk(text, usage_metadata=USAGE)


def test_local_model_needs_no_key_and_gets_more_time():
    model, = load_models(LOCAL)
    assert (model.provider, model.name) == ("ollama", "qwen3.5:4b") and isinstance(model.chat, OllamaChat)
    assert LOCAL.local and LOCAL.time_limit == 1800 and model.max_input_tokens + LOCAL.answer_tokens <= LOCAL.local_context


def test_api_models_keep_their_settings():
    online = replace(SETTINGS, models="groq:openai/gpt-oss-20b,ollama:qwen3.5:4b", groq_api_key="x")
    assert [model.provider for model in load_models(online)] == ["groq", "ollama"]
    assert not online.local and online.time_limit == 240


def test_tool_call_is_not_asked_twice(ollama):
    answers, asked = ollama
    call = {"name": "calculer", "args": {"calculs": []}, "id": "a"}
    answers.append(AIMessageChunk("", tool_calls=[call], usage_metadata=USAGE))
    assert ask().tool_calls[0]["name"] == "calculer" and len(asked) == 1


def test_text_is_turned_into_a_tool_call(ollama):
    answers, asked = ollama
    answers += [written("Je vais chercher."), written('{"name": "chercher_chiffres", "arguments": {"mesures": ["revenu"]}}')]
    answer = ask()
    assert [(call["name"], call["args"]) for call in answer.tool_calls] == [("chercher_chiffres", {"mesures": ["revenu"]})]
    assert answer.usage_metadata["total_tokens"] == 220 and "format" in asked[1][1] and "calculer" in asked[1][0][-1].text


def test_badly_written_tool_call_is_asked_again(ollama):
    answers, asked = ollama
    answers += [ResponseError("XML syntax error on line 11: unexpected EOF", 500), written('{"name": "calculer", "arguments": {"calculs": []}}')]
    assert ask().tool_calls[0]["name"] == "calculer" and len(asked) == 2


def test_other_ollama_errors_are_left_to_the_model_chain(ollama):
    answers, asked = ollama
    answers.append(ResponseError("model 'x' not found", 404))
    with pytest.raises(ResponseError):
        ask()
    assert len(asked) == 1


def test_text_with_proofs_is_left_to_the_guard(ollama):
    answers, asked = ollama
    answers.append(written("Le revenu est de 391,0 milliards [C1]."))
    assert ask().text.endswith("[C1].") and len(asked) == 1


def test_unreadable_answer_is_tried_again_later(ollama):
    answers, _ = ollama
    answers += [written(""), written('{"name": "calcu')]
    answer = ask()
    assert isinstance(answer, AIMessage) and answer.tool_calls == []


def test_shared_types_are_moved_where_the_schema_looks_for_them():
    tool = {"function": {"name": "x", "parameters": {"type": "object", "$defs": {"A": {"type": "string"}},
                                                     "properties": {"a": {"$ref": "#/$defs/A"}}}}}
    schema = one_call([tool])
    assert schema["$defs"] == {"A": {"type": "string"}} and "$defs" not in schema["anyOf"][0]["properties"]["arguments"]


def test_ollama_not_started_is_said_clearly():
    assert diagnose(ConnectionError("Failed to connect to Ollama.")).reason == "Ollama n'est pas démarré"
