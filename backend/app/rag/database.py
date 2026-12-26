"""Lecture des résultats v1.4 et écriture des chunks. Les tables existantes sont seulement lues."""
from __future__ import annotations

import asyncio
import json
import signal
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import TextClause, bindparam, delete, insert, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.models.chunk import chunks as chunks_table

from .chunking import Chunk, DocumentInput, FilingInfo
from .config import PROCESSING_VERSION, USABLE_STATUSES

T = TypeVar("T")

# Un seul traitement par filing : le plus récent de la v1.4.
FILINGS = """
    SELECT DISTINCT ON (f.id) f.id AS filing_id, r.id AS run_id, f.accession_number, f.form_type, f.fiscal_year,
           f.fiscal_period, f.filing_date, f.report_date, c.cik, c.name, c.ticker,
           (SELECT count(*) FROM financial_tables t WHERE t.run_id = r.id) AS tables
    FROM processing_runs r
    JOIN filings f ON f.id = r.filing_id
    JOIN companies c ON c.id = f.company_id
    WHERE r.version = :version AND r.status IN :statuses
    ORDER BY f.id, r.finished_at DESC NULLS LAST
"""
FORM_ORDER = {"10-K": 0, "10-Q": 1}


def run_async(work: Callable[[AsyncConnection], Awaitable[T]], *, write: bool = False) -> T:
    """Ouvre une connexion, fait le travail, puis referme tout. `write` valide la transaction."""
    from app.db.session import engine

    async def main() -> T:
        # Sans cette ligne, Ctrl + C attendrait la fin du filing en cours.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            async with (engine.begin() if write else engine.connect()) as connection:
                return await work(connection)
        finally:
            await engine.dispose()

    # psycopg asynchrone demande cette boucle sous Windows.
    return asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)


def statement(query: str, params: dict[str, Any]) -> TextClause:
    """Prépare une requête. Une liste devient « IN (…) »."""
    result = text(query)
    for name, value in params.items():
        if isinstance(value, (list, tuple)):
            result = result.bindparams(bindparam(name, expanding=True))
    return result


async def fetch(connection: AsyncConnection, query: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in (await connection.execute(statement(query, params), params)).mappings()]


def as_json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


async def list_filings(connection: AsyncConnection) -> list[dict[str, Any]]:
    """Les 10-K d'abord, puis les 10-Q, puis les 8-K : une nuit interrompue garde l'essentiel."""
    rows = await fetch(connection, FILINGS, version=PROCESSING_VERSION, statuses=list(USABLE_STATUSES))
    return sorted(rows, key=lambda row: (FORM_ORDER.get(row["form_type"], 2), -(row["filing_date"].toordinal()),
                                         row["accession_number"]))


def filing_info(row: dict[str, Any]) -> FilingInfo:
    return FilingInfo(
        filing_id=str(row["filing_id"]), run_id=str(row["run_id"]), accession=row["accession_number"], cik=row["cik"],
        company=row["name"], ticker=row["ticker"], form_type=row["form_type"], fiscal_year=row["fiscal_year"],
        fiscal_period=row["fiscal_period"], filing_date=row["filing_date"].isoformat(),
        report_date=row["report_date"].isoformat() if row["report_date"] else None,
    )


def read_objects(storage: Any, keys: list[str]) -> dict[str, Any]:
    """Lit des fichiers JSON de MinIO, plusieurs à la fois."""
    def read(key: str) -> Any:
        with TemporaryDirectory(prefix="rag-") as folder:
            path = Path(folder) / "objet.json"
            storage.download_file(key, path)
            return json.loads(path.read_text(encoding="utf-8"))

    unique = list(dict.fromkeys(keys))
    with ThreadPoolExecutor(4) as pool:
        return dict(zip(unique, pool.map(read, unique)))


async def load_documents(connection: AsyncConnection, storage: Any, run_id: str) -> list[DocumentInput]:
    run = UUID(run_id)
    documents = await fetch(
        connection,
        "SELECT p.document_id, p.storage_key, d.source_url, d.original_filename, d.document_metadata "
        "FROM processed_documents p JOIN documents d ON d.id = p.document_id WHERE p.run_id = :run", run=run)
    tables = {row["table_id"]: {**as_json(row["metadata"]), "table_id": row["table_id"], "title": row["title"],
                                "section": row["section"], "classification": row["classification"], "rows": []}
              for row in await fetch(connection, "SELECT table_id, title, section, classification, metadata "
                                                 "FROM financial_tables WHERE run_id = :run", run=run)}
    for row in await fetch(connection, "SELECT table_id, row_data FROM financial_table_rows "
                                       "WHERE run_id = :run ORDER BY table_id, row_index", run=run):
        tables[row["table_id"]]["rows"].append(as_json(row["row_data"]))
    images = await fetch(
        connection, "SELECT image_id, document_id, section, image_type, sha256, storage_key, metadata "
                    "FROM document_images WHERE run_id = :run AND relevant ORDER BY image_id", run=run)

    objects = await asyncio.to_thread(
        read_objects, storage, [row["storage_key"] for row in documents] + [row["storage_key"] for row in images])
    by_document: dict[Any, list[dict[str, Any]]] = {}
    seen: set[str] = set()
    for row in images:
        if row["sha256"] in seen:          # la même image répétée dans un filing donne un seul chunk
            continue
        seen.add(row["sha256"])
        analysis = objects[row["storage_key"]].get("analysis") or {}
        metadata = as_json(row["metadata"]) or {}
        by_document.setdefault(row["document_id"], []).append({
            "image_id": row["image_id"], "section": row["section"], "image_type": row["image_type"],
            "storage_key": row["storage_key"], "src": metadata.get("src"), "xpath": metadata.get("xpath"),
            "description": analysis.get("description"), "ocr": (analysis.get("ocr") or {}).get("text"),
        })
    result = [
        DocumentInput(
            document_id=str(row["document_id"]), url=row["source_url"], filename=row["original_filename"],
            role=(as_json(row["document_metadata"]) or {}).get("role", ""), blocks=objects[row["storage_key"]]["blocks"],
            tables=tables, images=by_document.get(row["document_id"], []),
        ) for row in documents
    ]
    return sorted(result, key=lambda document: (document.role != "primary", document.filename))


# --- table chunks --------------------------------------------------------------------------


async def chunks_table_exists(connection: AsyncConnection) -> bool:
    return (await fetch(connection, "SELECT to_regclass('chunks') IS NOT NULL AS ok"))[0]["ok"]


async def finished_filings(connection: AsyncConnection, chunker: str) -> set[tuple[str, str]]:
    rows = await fetch(connection, "SELECT DISTINCT filing_id, run_id FROM chunks WHERE chunker = :chunker", chunker=chunker)
    return {(str(row["filing_id"]), str(row["run_id"])) for row in rows}


async def replace_chunks(connection: AsyncConnection, filing: FilingInfo, chunker: str, items: list[Chunk]) -> None:
    """Remplace les chunks d'un filing en une seule transaction : jamais de filing à moitié découpé."""
    await connection.execute(delete(chunks_table).where(chunks_table.c.filing_id == UUID(filing.filing_id)))
    rows = [{
        "id": UUID(chunk.id), "run_id": UUID(filing.run_id), "filing_id": UUID(filing.filing_id),
        "document_id": UUID(chunk.document_id), "position": chunk.position, "kind": chunk.kind,
        "section": chunk.section, "title": chunk.title, "context": chunk.context, "content": chunk.content,
        "metadata": chunk.metadata, "chunker": chunker,
    } for chunk in items]
    for start in range(0, len(rows), 500):
        await connection.execute(insert(chunks_table), rows[start:start + 500])


async def load_chunks(connection: AsyncConnection, filing_id: str) -> list[dict[str, Any]]:
    return await fetch(
        connection, "SELECT c.id, c.filing_id, c.document_id, c.position, c.kind, c.section, c.title, c.context, "
                    "c.content, c.metadata FROM chunks c JOIN documents d ON d.id = c.document_id "
                    "WHERE c.filing_id = :filing ORDER BY d.original_filename, c.position", filing=UUID(filing_id))
