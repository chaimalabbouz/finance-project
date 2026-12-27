"""Ce que l'API reçoit et rend pour une question, une preuve et un document.

Ces modèles servent aussi de filtre : un champ qui n'est pas écrit ici ne sort jamais de l'API.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.schemas.common import CleanText, UtcDatetime, limited_text

Status = Literal["complete", "partielle", "introuvable", "hors_donnees", "precision", "conversation", "panne"]


# --- ce que la page envoie ---------------------------------------------------------------------


class HistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: limited_text(20_000, minimum=0, strip=False)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: CleanText
    conversation_id: UUID | None = None                                    # connecté seulement
    history: list[HistoryMessage] = Field(default_factory=list, max_length=6)      # invité seulement


# --- les preuves -------------------------------------------------------------------------------


class Line(BaseModel):
    """Une ligne de tableau. `n` est le numéro utilisé dans [T1_3_2] : ligne 3, 2e montant, donc cells[2]."""

    n: int
    kind: Literal["text", "columns", "row"]
    cells: list[str]


class DocumentLink(BaseModel):
    id: str | None                      # vide si le document n'est pas lisible dans le site
    name: str
    url: str
    position: int | None = None         # place du passage dans le document


class EvidenceBase(BaseModel):
    id: str
    title: str
    company: str
    period: str
    document: DocumentLink | None


class PassageEvidence(EvidenceBase):
    kind: Literal["passage"] = "passage"
    section: str | None
    text: str


class TableEvidence(EvidenceBase):
    kind: Literal["tableau"] = "tableau"
    section: str | None
    lines: list[Line]


class FigureEvidence(EvidenceBase):
    kind: Literal["chiffre"] = "chiffre"
    value: str
    unit: str
    display: str
    detail: str


class ResultEvidence(EvidenceBase):
    kind: Literal["resultat"] = "resultat"
    value: str
    unit: str
    display: str
    formula: str
    sources: list[str]


EvidenceItem = PassageEvidence | TableEvidence | FigureEvidence | ResultEvidence


# --- la réponse --------------------------------------------------------------------------------


class StepItem(BaseModel):
    n: int
    action: str
    label: str
    detail: str
    status: Literal["ok", "failed"]
    evidence_count: int
    seconds: float


class AssistantMessage(BaseModel):
    id: str
    role: Literal["assistant"] = "assistant"
    position: int | None
    status: Status
    content: str
    missing: list[str]
    evidence: list[Annotated[EvidenceItem, Field(discriminator="kind")]]
    steps: list[StepItem]
    seconds: float
    created_at: UtcDatetime


# --- le document complet -----------------------------------------------------------------------


class DocumentInfo(BaseModel):
    id: str
    name: str
    company: str
    form: str
    filing_date: date
    url: str
    blocks: int


class TextBlock(BaseModel):
    position: int
    kind: Literal["text", "image"]
    section: str | None
    text: str


class TableBlock(BaseModel):
    position: int
    kind: Literal["table"] = "table"
    section: str | None
    lines: list[Line]


class BlockPage(BaseModel):
    items: list[Annotated[TextBlock | TableBlock, Field(discriminator="kind")]]
    has_before: bool
    has_after: bool
