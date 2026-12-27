"""Les types partagés par toutes les routes."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Response
from pydantic import AfterValidator, PlainSerializer, StringConstraints


def iso(moment: datetime) -> str:
    """2026-12-27T09:30:00Z"""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def storable(text: str) -> str:
    """PostgreSQL refuse le caractère nul et les demi-caractères Unicode."""
    if "\x00" in text or any("\ud800" <= letter <= "\udfff" for letter in text):
        raise ValueError("caractère interdit")
    return text


UtcDatetime = Annotated[datetime, PlainSerializer(iso, return_type=str)]


def limited_text(maximum: int, minimum: int = 1, strip: bool = True) -> Any:
    """Un texte que la base accepte, sans espaces inutiles autour."""
    return Annotated[str, StringConstraints(min_length=minimum, max_length=maximum, strip_whitespace=strip), AfterValidator(storable)]


CleanText = limited_text(2000)
ShortText = limited_text(80)


def no_store(response: Response) -> None:
    """Le navigateur ne garde aucune copie : l'ordinateur est peut-être partagé."""
    response.headers["Cache-Control"] = "no-store"
