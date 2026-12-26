"""Une petite base en mémoire et un faux LLM : les tests des agents tournent sans clé, sans Docker et sans réseau."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from langchain_core.documents import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agents.catalog import Catalog
from app.agents.config import AgentSettings
from app.agents.corpus import Company, Corpus, Filing
from app.agents.facts import FactStore
from app.agents.llm import Model, ModelChain
from app.agents.service import FinancialAssistant
from app.agents.skills import SkillLibrary
from app.agents.tools import Toolbox

SETTINGS = AgentSettings(models="", google_api_key="", groq_api_key="", cohere_api_key="", rerank_model="")
USD = {"numerator": ["{http://www.xbrl.org/2003/iso4217}USD"], "denominator": []}
PER_SHARE = {"numerator": ["{http://www.xbrl.org/2003/iso4217}USD"], "denominator": ["{http://www.xbrl.org/2003/instance}shares"]}


def filing(name: str, form: str, report: date, filed: date) -> Filing:
    return Filing(f"filing-{name}", f"run-{name}", form, name, filed, report, f"https://www.sec.gov/{name}.htm")


APPLE = Company("0000320193", "Apple", "AAPL", [
    filing("a22", "10-K", date(2022, 9, 24), date(2022, 10, 28)), filing("a23", "10-K", date(2023, 9, 30), date(2023, 11, 3)),
    filing("a24", "10-K", date(2024, 9, 28), date(2024, 11, 1)), filing("a24q3", "10-Q", date(2024, 6, 29), date(2024, 8, 2)),
    filing("a24r", "8-K", date(2024, 10, 31), date(2024, 10, 31))])
NVIDIA = Company("0001045810", "NVIDIA", "NVDA", [
    filing("n24", "10-K", date(2024, 1, 28), date(2024, 2, 21)), filing("n25q3", "10-Q", date(2024, 10, 27), date(2024, 11, 20)),
    filing("n25", "10-K", date(2025, 1, 26), date(2025, 2, 26))])


def fact(run: str, concept: str, start: date | None, end: date, value: str, unit: dict = USD, dimensions: dict | None = None,
         decimals: str = "-6") -> dict[str, Any]:
    return {"run_id": f"run-{run}", "concept_name": concept, "label": concept, "period_start": start, "period_end": end, "unit": unit,
            "dimensions": dimensions or {}, "value_numeric": Decimal(value), "decimals": decimals}


Y22, Y23, Y24 = ((date(2021, 9, 26), date(2022, 9, 24)), (date(2022, 9, 25), date(2023, 9, 30)), (date(2023, 10, 1), date(2024, 9, 28)))
REVENUE = "RevenueFromContractWithCustomerExcludingAssessedTax"
IPHONE = {"{http://fasb.org/srt/2024}ProductOrServiceAxis": {"member": "{http://www.apple.com/20240928}IPhoneMember"}}
FACTS = [
    fact("a22", REVENUE, *Y22, "394328000000"), fact("a23", REVENUE, *Y23, "383285000000"), fact("a24", REVENUE, *Y24, "391035000000"),
    fact("a24", REVENUE, *Y23, "383285000000"), fact("a24", REVENUE, *Y24, "201183000000", dimensions=IPHONE),
    fact("a24q3", REVENUE, date(2023, 10, 1), date(2024, 6, 29), "296105000000"),
    fact("a24q3", REVENUE, date(2024, 3, 31), date(2024, 6, 29), "85777000000"),
    fact("a22", "NetIncomeLoss", *Y22, "99803000000"), fact("a23", "NetIncomeLoss", *Y23, "96995000000"),
    fact("a24", "NetIncomeLoss", *Y24, "93736000000"),
    fact("a24", "StockholdersEquity", None, date(2024, 9, 28), "56950000000"),
    fact("n24", "EarningsPerShareDiluted", date(2023, 1, 30), date(2024, 1, 28), "11.93", PER_SHARE, decimals="2"),
    fact("n25", "EarningsPerShareDiluted", date(2023, 1, 30), date(2024, 1, 28), "1.19", PER_SHARE, decimals="2"),
    fact("n25", "EarningsPerShareDiluted", date(2024, 1, 29), date(2025, 1, 26), "2.94", PER_SHARE, decimals="2"),
    fact("n25q3", "Revenues", date(2024, 7, 29), date(2024, 10, 27), "35082000000"),
]


class FakeDatabase:
    """Répond aux deux requêtes de FactStore avec la liste ci-dessus."""

    def __init__(self, facts: list[dict[str, Any]] = FACTS) -> None:
        self.facts, self.queries = facts, 0

    def read(self, query: str, **params: Any) -> list[dict[str, Any]]:
        self.queries += 1
        rows = [row for row in self.facts if row["run_id"] in params["runs"]]
        if "concepts" in params:
            return [row for row in rows if row["concept_name"] in params["concepts"]]
        return [{"concept_name": row["concept_name"], "label": row["label"], "first": row["period_end"], "last": row["period_end"]}
                for row in rows]


def document(number: int, text: str, kind: str = "text", **extra: Any) -> Document:
    return Document(id=f"chunk-{number}", page_content=f"Apple (AAPL) | 10-K | 2024 FY | Item 7\n{text}", metadata={
        "company": "Apple", "form_type": "10-K", "fiscal_year": 2024, "fiscal_period": "FY", "filing_date": "2024-11-01",
        "url": "https://www.sec.gov/a24.htm", "kind": kind, **extra})


TAX = document(1, "The effective tax rate increased due to a one-time income tax charge of $10.2 billion related to the State Aid Decision.")
TABLE = document(2, "Term debt\nAmounts in millions of USD\nColumns: – | 2024 | 2023\nCommercial paper | 9,967 | 5,985\nChange | (2)% | 7%",
                 "table", scale=1_000_000, unit="USD", scale_missing=False)


class FakePassages:
    def __init__(self) -> None:
        self.requests: list[tuple[str, list[dict], int]] = []

    def search(self, text: str, groups: list[dict], limit: int) -> tuple[list[Document], None]:
        self.requests.append((text, groups, limit))
        return [TABLE if groups[0].get("kind") == ["table"] else TAX], None

    def around(self, chunk_id: str) -> list[dict[str, Any]]:
        return [{"id": "chunk-9", "kind": "text", "context": "Apple (AAPL) | 10-K | 2024 FY | Item 7", "content": "Next passage",
                 "metadata": TAX.metadata}]


Script = Callable[[str, list, list[str]], Any]


class FakeLLM(BaseChatModel):
    """`script(agent, messages, outils)` rend les appels d'outils à faire, ou lève une erreur."""

    script: Any
    tools: list[str] = []

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools: list[Any], **options: Any) -> FakeLLM:
        return self.model_copy(update={"tools": [tool.name for tool in tools]})

    def _generate(self, messages: list, stop: Any = None, run_manager: Any = None, **options: Any) -> ChatResult:
        system = messages[0].text
        agent = next(name for name in ("orchestrateur", "recherche", "analyse") if system.startswith(
            {"orchestrateur": "Tu es l'orchestrateur", "recherche": "Tu es l'agent de recherche", "analyse": "Tu es l'agent d'analyse"}[name]))
        calls = self.script(agent, messages[1:], self.tools)
        message = AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call-{len(messages)}-{i}"} for i, (name, args) in enumerate(calls)],
                            usage_metadata={"input_tokens": 100, "output_tokens": 10, "total_tokens": 110})
        return ChatResult(generations=[ChatGeneration(message=message)])


def fake_model(script: Script, name: str = "faux", **options: Any) -> Model:
    return Model("test", name, FakeLLM(script=script), options.get("calls_per_minute", 1000), options.get("max_input_tokens", 100_000),
                 options.get("tokens_per_minute", 10_000_000))


def build_toolbox() -> Toolbox:
    return Toolbox(Corpus([APPLE, NVIDIA]), Catalog(), FactStore(FakeDatabase()), FakePassages(), SkillLibrary(), SETTINGS)


def build_assistant(*scripts: Script, pauses: list[float] | None = None, toolbox: Toolbox | None = None) -> FinancialAssistant:
    pauses = pauses if pauses is not None else []
    models = ModelChain([fake_model(script, f"faux-{i}") for i, script in enumerate(scripts, 1)], SETTINGS, sleep=pauses.append)
    return FinancialAssistant(toolbox or build_toolbox(), models, SETTINGS)


