"""Lire un document complet : début, autour d'un passage, suite, et document inconnu."""
from uuid import uuid4

import pytest

pytest.importorskip("app.api.errors", reason="Les fichiers de l'étape 1A ne sont pas encore installés")
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.api.documents import router
from app.api.errors import ApiError
from app.services import documents

DOCUMENT = uuid4()
DATA = {"company": "Apple", "form_type": "10-K", "filing_date": "2024-11-01", "url": "https://www.sec.gov/a24.htm", "cik": "0000320193"}


class FakeDatabase:
    """100 blocs, avec un tableau en position 42."""

    def read(self, query, **params):
        known = params["id"] == DOCUMENT
        if query == documents.COUNT:
            return [{"blocks": 100 if known else 0}]
        if query == documents.FIRST_BLOCK:
            return [{"metadata": DATA}] if known else []
        return [{"position": n, "kind": "table" if n == 42 else "text", "section": "Item 7", "content": "Columns: 2024\nSales | 1" if n == 42 else f"bloc {n}"}
                for n in range(params["start"], params["stop"])]


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    app.add_exception_handler(ApiError, lambda request, error: JSONResponse(error.body(), error.status))
    app.dependency_overrides[documents.api_database] = FakeDatabase
    return TestClient(app)


def test_document_sheet(client):
    assert client.get(f"/api/documents/{DOCUMENT}").json() == {
        "id": str(DOCUMENT), "name": "Apple, 10-K déposé le 01/11/2024", "company": "Apple", "form": "10-K", "filing_date": "2024-11-01",
        "url": "https://www.sec.gov/a24.htm", "blocks": 100}


@pytest.mark.parametrize(("query", "first", "last", "has_before", "has_after"), [
    ("", 0, 39, False, True), ("?around=42", 22, 61, True, True), ("?around=3&limit=10", 0, 9, False, True), ("?around=99&limit=10", 90, 99, True, False),
    ("?after=61", 62, 99, True, False), ("?before=22", 0, 21, False, True), ("?before=50&limit=10", 40, 49, True, True), ("?around=5000&limit=10", 90, 99, True, False)])
def test_windows(client, query, first, last, has_before, has_after):
    page = client.get(f"/api/documents/{DOCUMENT}/blocks{query}").json()
    positions = [item["position"] for item in page["items"]]
    assert positions == list(range(first, last + 1)) and (page["has_before"], page["has_after"]) == (has_before, has_after)


def test_table_block_and_end_of_document(client):
    [table] = client.get(f"/api/documents/{DOCUMENT}/blocks?after=41&limit=1").json()["items"]
    assert table == {"position": 42, "kind": "table", "section": "Item 7", "lines": [
        {"n": 1, "kind": "columns", "cells": ["2024"]}, {"n": 2, "kind": "row", "cells": ["Sales", "1"]}]}
    assert client.get(f"/api/documents/{DOCUMENT}/blocks?after=99").json() == {"items": [], "has_before": True, "has_after": False}
    assert client.get(f"/api/documents/{DOCUMENT}/blocks?before=0").json() == {"items": [], "has_before": False, "has_after": True}


def test_errors(client):
    for path in (f"/api/documents/{uuid4()}", f"/api/documents/{uuid4()}/blocks"):
        response = client.get(path)
        assert (response.status_code, response.json()["error"]["code"]) == (404, "introuvable")
    assert client.get(f"/api/documents/{DOCUMENT}/blocks?around=1&after=2").status_code == 422
    assert client.get(f"/api/documents/{DOCUMENT}/blocks?limit=101").status_code == 422
