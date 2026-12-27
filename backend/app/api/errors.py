"""Toutes les erreurs de l'API ont la même forme : {"error": {"code": ..., "message": ...}}."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

FIELDS = {"email": "L'e-mail", "password": "Le mot de passe", "display_name": "Le nom", "title": "Le titre", "question": "La question"}


class ApiError(Exception):
    """`field` dit à l'interface sous quel champ montrer le message."""

    def __init__(self, status: int, code: str, message: str, resets_at: datetime | None = None, field: str | None = None) -> None:
        super().__init__(code)
        self.status, self.code, self.message, self.resets_at, self.field = status, code, message, resets_at, field

    def body(self) -> dict[str, Any]:
        error = {"code": self.code, "message": self.message}
        if self.resets_at:
            error["resets_at"] = self.resets_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        if self.field:
            error["field"] = self.field
        return {"error": error}


def not_found(message: str = "Cette page n'existe pas.") -> ApiError:
    return ApiError(404, "introuvable", message)


def login_required() -> ApiError:
    return ApiError(401, "connexion_requise", "Connecte-toi pour continuer.")


def explain(problem: dict[str, Any]) -> ApiError:
    """Traduit une erreur de Pydantic, sans jamais répéter la valeur reçue : c'est peut-être un mot de passe."""
    place = [part for part in problem["loc"] if isinstance(part, str)]
    if place[0] == "path":                   # un identifiant mal écrit ne désigne rien
        return not_found()
    field = place[1] if len(place) > 1 and problem["type"] != "json_invalid" else None
    name, limits = FIELDS.get(field, f"Le champ « {field} »"), problem.get("ctx", {})
    match problem["type"]:
        case "missing":
            message = f"{name} est obligatoire."
        case "string_too_short" if limits["min_length"] == 1:
            message = f"{name} ne peut pas être vide."
        case "string_too_short":
            message = f"{name} doit avoir au moins {limits['min_length']} caractères."
        case "string_too_long":
            message = f"{name} doit avoir au plus {limits['max_length']} caractères."
        case _:
            message = f"{name} n'est pas valide."
    return ApiError(422, "donnees_invalides", message if field else "La demande n'est pas valide.", field=field)


def install_error_handlers(app: FastAPI) -> None:
    def respond(error: ApiError, headers: dict[str, str] | None = None) -> JSONResponse:
        return JSONResponse(error.body(), error.status, headers)

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return respond(exc)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        return respond(explain(exc.errors()[0]))

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        error = not_found() if exc.status_code == 404 else ApiError(exc.status_code, "donnees_invalides", "La demande n'est pas valide.")
        return respond(error, exc.headers)

    @app.exception_handler(Exception)
    async def crash(_: Request, __: Exception) -> JSONResponse:        # le serveur écrit déjà le détail dans son journal
        return respond(ApiError(500, "erreur_interne", "Une erreur est arrivée de notre côté. Réessaie dans un instant."))
