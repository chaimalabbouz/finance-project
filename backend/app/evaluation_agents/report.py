"""Le rapport d'une campagne : une page HTML autonome, et un CSV pour Excel."""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from collections.abc import Iterable
from html import escape
from pathlib import Path
from statistics import mean, median

from app.agents.contracts import Answer, Step

from .checks import LABELS
from .metrics import METRIC_INFO, RULES, Score
from .runner import Outcome
from .scenarios import Scenario
from .trace import ALLOWED_TOOLS, chosen_calls

STATUSES = {"ok": "", "repeated": "déjà demandé, résultat réutilisé", "refused": "refusé par le code", "failed": "échec"}
CSS = """
:root{--fond:#fff;--texte:#1b2430;--doux:#5b6675;--trait:#d9dee5;--bande:#f4f6f8;--bon:#17663a;--mauvais:#a3261d;--moyen:#7a5200}
@media(prefers-color-scheme:dark){:root{--fond:#14181d;--texte:#e6eaef;--doux:#9aa6b4;--trait:#313a45;--bande:#1c222a;--bon:#6fcf97;--mauvais:#ff9d94;--moyen:#e9bd62}}
*{box-sizing:border-box}body{margin:0 auto;max-width:1060px;padding:2rem 1.25rem 4rem;font:16px/1.55 system-ui,sans-serif;color:var(--texte);background:var(--fond)}
h1{font-size:1.7rem;line-height:1.2;margin:0 0 .4rem}h2{font-size:1.2rem;margin:2.6rem 0 .5rem}h3{font-size:1rem;margin:1.2rem 0 .3rem}p{max-width:72ch;margin:.4rem 0}
.doux{color:var(--doux)}.bon{color:var(--bon);font-weight:600}.mauvais{color:var(--mauvais);font-weight:600}.moyen{color:var(--moyen);font-weight:600}
.table{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.93rem}th,td{padding:.45rem .7rem .45rem 0;text-align:left;vertical-align:top;border-bottom:1px solid var(--trait)}
th{font-weight:600;color:var(--doux)}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
details{border-bottom:1px solid var(--trait)}summary{cursor:pointer;padding:.6rem 0}details>div{padding:0 0 1.2rem 1.1rem}
.reponse{background:var(--bande);padding:.7rem .9rem;border-radius:6px;white-space:pre-wrap;overflow-wrap:anywhere}
.avis{border:1px solid var(--moyen);border-radius:6px;padding:.7rem .9rem;margin:1rem 0}ol.trace{padding-left:1.4rem;margin:.3rem 0}ol.trace li{margin:.3rem 0;overflow-wrap:anywhere}code{font-size:.9em}
"""


def percent(value: float | None) -> str:
    return "–" if value is None else f"{value * 100:.0f} %"


def _number(value: float) -> str:
    return f"{value:,.0f}".replace(",", "\u202f")


def _table(head: list[str], rows: Iterable[list[str]], numbers: int = 0) -> str:
    """`numbers` : combien de colonnes, à partir de la droite, sont des nombres."""
    def line(cells: list[str], tag: str) -> str:
        start = len(cells) - numbers
        return "<tr>" + "".join(f"<{tag}{' class=n' if i >= start else ''}>{cell}</{tag}>" for i, cell in enumerate(cells)) + "</tr>"

    return f"<div class=table><table>{line(head, 'th')}{''.join(line(row, 'td') for row in rows)}</table></div>"


def _verdict(good: bool, yes: str = "réussi", no: str = "échoué") -> str:
    return f"<span class={'bon' if good else 'mauvais'}>{yes if good else no}</span>"


def averages(outcomes: list[Outcome]) -> dict[str, tuple[float, int]]:
    """Moyenne et nombre de scénarios notés, pour chaque métrique Ragas."""
    values: dict[str, list[float]] = defaultdict(list)
    for outcome in outcomes:
        for name, score in outcome.scores.items():
            if score.value is not None:
                values[name].append(score.value)
    return {name: (mean(values[name]), len(values[name])) for name in METRIC_INFO if values[name]}


def _answer_models(outcomes: list[Outcome]) -> set[str]:
    return {call.model for outcome in outcomes for call in outcome.record.answer.calls
            if call.status == "ok" and call.agent in ALLOWED_TOOLS}


def _judge_models(outcomes: list[Outcome]) -> set[str]:
    return {call.model for outcome in outcomes for call in outcome.record.judge_calls if call.status == "ok"}


def write_csv(outcomes: list[Outcome], path: Path) -> None:
    def cell(value: float | None) -> str:
        return "" if value is None else f"{value:.3f}".replace(".", ",")

    with path.open("w", newline="", encoding="utf-8-sig") as file:      # Excel en français : point-virgule et virgule
        writer = csv.writer(file, delimiter=";")
        writer.writerow(["scénario", "catégorie", "question", "réussi", *LABELS.values(), *(info.label for info in METRIC_INFO.values()),
                         "outils appelés", "tokens entrée", "tokens sortie", "secondes"])
        for outcome in outcomes:
            answer = outcome.record.answer
            writer.writerow([outcome.scenario.id, outcome.scenario.categorie, outcome.scenario.question, "oui" if outcome.success else "non",
                             *("" if name not in outcome.checks else "oui" if outcome.checks[name].ok else "non" for name in LABELS),
                             *(cell(outcome.scores.get(name, Score()).value) for name in METRIC_INFO),
                             len(answer.steps), answer.input_tokens, answer.output_tokens, cell(answer.seconds)])


def write_html(outcomes: list[Outcome], planned: list[Scenario], path: Path, notice: str = "") -> None:
    parts = [_summary(outcomes, planned, notice), _ragas(outcomes), _checks(outcomes), _categories(outcomes), _tools(outcomes),
             _cost(outcomes), "<h2>Chaque scénario, avec le chemin suivi par les agents</h2>", *map(_scenario, outcomes), _method(outcomes)]
    path.write_text("<!doctype html><html lang=fr><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                    f"<title>Tests des agents du RAG financier</title><style>{CSS}</style><body>{''.join(parts)}</body></html>", encoding="utf-8")


def _summary(outcomes: list[Outcome], planned: list[Scenario], notice: str) -> str:
    good = sum(outcome.success for outcome in outcomes)
    dates = sorted(outcome.record.date[:10] for outcome in outcomes)
    answers, judges = _answer_models(outcomes), _judge_models(outcomes)
    lines = ["<h1>Tests des agents du RAG financier</h1>",
             f"<p class=doux>{' au '.join(dict.fromkeys((dates[0], dates[-1])))}. Modèles des agents : {escape(', '.join(sorted(answers)) or 'aucun')}. "
             f"Juge Ragas : {escape(', '.join(sorted(judges)) or 'pas encore lancé')}.</p>",
             f"<p><strong>{good} scénarios réussis sur {len(outcomes)} testés.</strong> Un scénario est réussi quand tous les contrôles "
             "faits par le code sont bons. Les notes Ragas, données par un LLM, sont présentées à part.</p>"]
    if notice:
        lines.append(f"<div class=avis>{escape(notice)}</div>")
    if waiting := len(planned) - len(outcomes):
        lines.append(f"<div class=avis>Campagne non terminée : {waiting} scénarios sur {len(planned)} n'ont pas encore de réponse.</div>")
    if shared := answers & judges:
        lines.append(f"<div class=avis>{escape(', '.join(sorted(shared)))} a servi à répondre et à noter. Un modèle peut être "
                     "indulgent avec ses propres réponses : regarde d'abord les contrôles faits par le code.</div>")
    return "".join(lines)


def _ragas(outcomes: list[Outcome]) -> str:
    rows = []
    results = averages(outcomes)
    for name, info in METRIC_INFO.items():
        value, count = results.get(name, (None, 0))
        style = "doux" if value is None else "bon" if value >= info.target else "mauvais"
        rows.append([f"<strong>{info.label}</strong>", info.question, "code" if name in RULES else "LLM",
                     str(count), percent(info.target), f"<span class={style}>{percent(value)}</span>"])
    return ("<h2>Métriques Ragas</h2>" + _table(["Métrique", "Ce qu'elle mesure", "Notée par", "Scénarios", "Objectif", "Résultat"], rows, 3)
            + "<p class=doux>Les objectifs sont ceux choisis pour ce projet, ce ne sont pas des normes.</p>")


def _checks(outcomes: list[Outcome]) -> str:
    rows = []
    for name, label in LABELS.items():
        found = [(outcome.scenario.id, outcome.checks[name].ok) for outcome in outcomes if name in outcome.checks]
        failed = [scenario for scenario, ok in found if not ok]
        rows.append([label, ", ".join(failed) or "aucun", f"{len(found) - len(failed)} sur {len(found)}"])
    return "<h2>Contrôles faits par le code</h2>" + _table(["Contrôle", "Scénarios en échec", "Réussis"], rows, 1)


def _categories(outcomes: list[Outcome]) -> str:
    groups: dict[str, list[Outcome]] = defaultdict(list)
    for outcome in outcomes:
        groups[outcome.scenario.categorie].append(outcome)
    rows = [[escape(name[:1].upper() + name[1:]), f"{sum(item.success for item in items)} sur {len(items)}",
             f"{median(item.record.answer.seconds for item in items):.1f} s",
             _number(median(item.record.answer.input_tokens + item.record.answer.output_tokens for item in items))]
            for name, items in groups.items()]
    return "<h2>Par type de question</h2>" + _table(["Type", "Réussis", "Durée médiane", "Tokens médians"], rows, 3)


def _tools(outcomes: list[Outcome]) -> str:
    steps: list[Step] = [step for outcome in outcomes for step in outcome.record.answer.steps]
    rows = []
    for agent, tools in ALLOWED_TOOLS.items():
        for tool in sorted(tools | {step.tool for step in steps if step.agent == agent}):
            mine = [step for step in steps if step.agent == agent and step.tool == tool]
            states = Counter(step.status for step in mine)
            rows.append([agent, f"<code>{escape(tool)}</code>", str(len(mine)), str(states["repeated"]), str(states["refused"] + states["failed"]),
                         f"{mean(step.seconds for step in mine):.1f} s" if mine else "–"])
    wrong = []
    for outcome in outcomes:
        score = outcome.rules.get("tool_call_f1")
        if score and score.value is not None and score.value < 1:
            paths = [", ".join(f"{call.agent}.{call.outil}" for call in path) or "aucun outil" for path in outcome.scenario.chemins or []]
            chosen = ", ".join(call.name for call in chosen_calls(outcome.record.answer.steps)) or "aucun outil"
            wrong.append([outcome.scenario.id, escape(" ; ou ".join(paths)), escape(chosen), percent(score.value)])
    text = "<h2>Choix des outils</h2>" + _table(["Agent", "Outil", "Appels", "Répétés", "Refusés ou échoués", "Durée moyenne"], rows, 4)
    if wrong:
        text += "<h3>Choix différents de ceux attendus</h3>" + _table(["Scénario", "Attendu", "Choisi", "F1"], wrong, 1)
    return text


def _cost(outcomes: list[Outcome]) -> str:
    def row(label: str, calls: list) -> list[str]:
        return [label, str(len(calls)), _number(sum(call.input_tokens for call in calls)), _number(sum(call.output_tokens for call in calls))]

    by_agent: dict[str, list] = defaultdict(list)
    for outcome in outcomes:
        for call in outcome.record.answer.calls:
            by_agent[call.agent].append(call)
    rows = [row(escape(agent), calls) for agent, calls in by_agent.items()]
    if judge := [call for outcome in outcomes for call in outcome.record.judge_calls]:
        rows.append(row("juge Ragas", judge))
    return "<h2>Appels aux modèles</h2>" + _table(["Agent", "Appels", "Tokens en entrée", "Tokens en sortie"], rows, 3)


def _scenario(outcome: Outcome) -> str:
    scenario, answer = outcome.scenario, outcome.record.answer
    checks = [[LABELS[name], _verdict(check.ok), escape(check.detail)] for name, check in outcome.checks.items()]
    scores = [[METRIC_INFO[name].label, escape(score.detail), percent(score.value)] for name, score in outcome.scores.items() if name in METRIC_INFO]
    history = "".join(f"<p class=doux>{'Avant' if role == 'user' else 'Réponse d’avant'} : {escape(text)}</p>" for role, text in scenario.historique)
    return (f"<details><summary><strong>{scenario.id}</strong> {escape(scenario.question)} {_verdict(outcome.success)}</summary><div>"
            f"<p class=doux>{escape(scenario.but)}</p>{history}<h3>Réponse obtenue</h3><div class=reponse>{escape(answer.text)}</div>"
            f"<h3>Réponse attendue</h3><p>{escape(scenario.reference)}</p><h3>Chemin suivi</h3>{_timeline(answer)}"
            f"<h3>Contrôles</h3>{_table(['Contrôle', 'Résultat', 'Détail'], checks)}"
            f"<h3>Notes Ragas</h3>{_table(['Métrique', 'Détail', 'Note'], scores, 1)}</div></details>")


def _timeline(answer: Answer) -> str:
    items = []
    for step in answer.steps:
        arguments = ", ".join(f"{name} = {value}" for name, value in step.arguments.items() if value not in (None, "", [], {}))
        result = ", ".join(step.evidence) or step.detail or "aucun résultat"
        state = f" <span class=moyen>{STATUSES[step.status]}</span>" if STATUSES[step.status] else ""
        items.append(f"<li><strong>{escape(step.agent)}</strong> (tour {step.round}) : <code>{escape(step.tool)}</code> "
                     f"<span class=doux>{escape(arguments[:400])}</span><br>rend {escape(result[:400])}, {step.seconds:.1f} s{state}</li>")
    return f"<ol class=trace>{''.join(items)}</ol>" if items else "<p>Aucun outil appelé.</p>"


def _method(outcomes: list[Outcome]) -> str:
    failed = sum(score.value is None for outcome in outcomes for score in outcome.record.judged.values())
    return ("<h2>Méthode et limites</h2>"
            "<p>Chaque question passe par le vrai système. Les chiffres attendus viennent des documents SEC, et les calculs attendus sont "
            "refaits par un test. Les questions servent à évaluer : si elles servent aussi à régler les agents, il faut en écrire de nouvelles.</p>"
            "<p>Les notes données par un LLM varient un peu d'un essai à l'autre. Avec peu de scénarios, un écart de quelques points entre "
            "deux campagnes ne prouve rien. Le choix d'outil est comparé sur l'agent, l'outil et les entreprises, pas sur le texte cherché.</p>"
            f"<p>Notes Ragas impossibles à calculer dans cette campagne : {failed}. Elles ne comptent pas dans les moyennes.</p>")
