"""Étapes longues : découper puis calculer les vecteurs. Les deux reprennent où elles se sont arrêtées."""
from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from .chunking import Result, chunk_document, lost_numbers
from .config import ChunkingSettings, SearchSettings
from .database import (filing_info, finished_filings, list_filings, load_chunks, load_documents, replace_chunks,
                       run_async)
from .embeddings import build_embeddings
from .vector_store import VectorStore

Say = Callable[[str], None]


def duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return f"{seconds:.0f} s"
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


FIRST_TRY = (("0000320193", "10-K"), ("0000019617", "10-Q"), ("0001045810", "8-K"))      # Apple, JPMorgan, NVIDIA
OTHER_COMPANIES = (("0001018724", "10-K"), ("0000104169", "10-Q"), ("0000034088", "10-K"), ("0001652044", "10-Q"),
                   ("0001326801", "10-K"), ("0000789019", "8-K"), ("0001045810", "8-K"))


def pick_examples(filings: list[dict[str, Any]], accessions: list[str] | None = None) -> list[dict[str, Any]]:
    """Trois filings variés. « autres » prend les autres entreprises, sinon on peut donner des numéros précis."""
    others = accessions == ["autres"]
    if accessions and not others:
        found = {row["accession_number"]: row for row in filings}
        missing = [accession for accession in accessions if accession not in found]
        if missing:
            raise ValueError(f"Filing introuvable en v1.4 : {', '.join(missing)}")
        return [found[accession] for accession in accessions]
    examples = []
    for cik, form in (OTHER_COMPANIES if others else FIRST_TRY):
        same_form = [row for row in filings if row["form_type"] == form]
        candidates = [row for row in same_form if row["cik"] == cik] or ([] if others else same_form)
        if form == "8-K":           # beaucoup de 8-K font une page : on prend un communiqué de résultats
            candidates = sorted(candidates, key=lambda row: -row["tables"])
        examples += candidates[:1]
    return examples


def chunk_filing(row: dict[str, Any], documents: list[Any], settings: ChunkingSettings) -> Result:
    total = Result()
    for document in documents:
        result = chunk_document(filing_info(row), document, settings)
        total.chunks += result.chunks
        total.excluded += result.excluded
    return total


def try_chunking(storage: Any, settings: ChunkingSettings,
                 accessions: list[str] | None = None) -> list[tuple[dict[str, Any], Result]]:
    """Découpe quelques filings sans rien écrire dans la base."""
    async def work(connection):
        examples = pick_examples(await list_filings(connection), accessions)
        return [(row, chunk_filing(row, await load_documents(connection, storage, str(row["run_id"])), settings))
                for row in examples]

    return run_async(work)


def chunk_everything(storage: Any, settings: ChunkingSettings, say: Say) -> dict[str, Any]:
    async def work(connection):
        from app.db.session import engine

        filings = await list_filings(connection)
        done = await finished_filings(connection, settings.version)
        todo = [row for row in filings if (str(row["filing_id"]), str(row["run_id"])) not in done]
        say(f"{len(filings)} filings en v1.4, dont {len(filings) - len(todo)} déjà découpés.")
        failures, empty, lost, started = [], [], [], time.monotonic()
        for number, row in enumerate(todo, 1):
            name = f"{row['form_type']} {row['accession_number']}"
            try:
                documents = await load_documents(connection, storage, str(row["run_id"]))
                result = chunk_filing(row, documents, settings)
                lost += [f"{name} : {number}" for document in documents for number in lost_numbers(document, result)]
                async with engine.begin() as writer:
                    await replace_chunks(writer, filing_info(row), settings.version, result.chunks)
            except Exception as exc:       # un filing en erreur ne doit pas arrêter les 372 autres
                await connection.rollback()
                failures.append(f"{name} : {type(exc).__name__}: {str(exc)[:200]}")
                say(f"[{number}/{len(todo)}] ERREUR {failures[-1]}")
                if len(failures) >= 5 and len(failures) == number:
                    raise RuntimeError("Les 5 premiers filings ont tous échoué, je m'arrête.") from exc
                continue
            if not result.chunks:
                empty.append(name)
            if number % 10 == 0 or number == len(todo):
                left = (time.monotonic() - started) / number * (len(todo) - number)
                say(f"[{number}/{len(todo)}] {name} : {len(result.chunks)} chunks | reste environ {duration(left)}")
        return {"filings": len(filings), "chunked": len(todo), "failures": failures, "empty": empty, "lost": lost}

    return run_async(work)


class Indexer:
    """Calcule les vecteurs manquants et les range dans Qdrant."""

    def __init__(self, settings: SearchSettings) -> None:
        self.settings = settings
        self.embeddings = build_embeddings(settings)
        self.store = VectorStore(settings)

    def prepare(self) -> None:
        self.store.prepare(len(self.embeddings.embed_documents(["test"])[0]))

    def embed(self, texts: list[str]) -> list[list[float]]:
        for attempt in range(3):
            try:
                return self.embeddings.embed_documents(texts)
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(5 * (attempt + 1))
        raise AssertionError

    def missing(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        existing = self.store.existing([str(row["id"]) for row in rows])
        return [row for row in rows if str(row["id"]) not in existing]

    def index(self, rows: list[dict[str, Any]], after_batch: Callable[[list[dict[str, Any]]], None]) -> None:
        """`rows` contient tous les chunks d'un filing. Les longueurs proches vont ensemble : c'est plus rapide."""
        todo = sorted(self.missing(rows), key=lambda row: len(row["content"]))
        for start in range(0, len(todo), self.settings.batch_size):
            batch = todo[start:start + self.settings.batch_size]
            self.store.add(batch, self.embed([f"{row['context']}\n{row['content']}" for row in batch]))
            after_batch(batch)
        if rows:
            self.store.remove_outdated(str(rows[0]["filing_id"]), [str(row["id"]) for row in rows])


def characters(rows: list[dict[str, Any]]) -> int:
    return sum(len(row["context"]) + len(row["content"]) + 1 for row in rows)


def index_filings(settings: SearchSettings, say: Say) -> dict[str, Any]:
    """Calcule sur ce PC tous les vecteurs qui manquent."""
    async def work(connection):
        filings = await list_filings(connection)
        sizes = await connection.exec_driver_sql(
            "SELECT filing_id, count(*), sum(length(context) + length(content) + 1) FROM chunks GROUP BY filing_id")
        size_of = {str(row[0]): (row[1], int(row[2])) for row in sizes}
        total = sum(size_of.get(str(row["filing_id"]), (0, 0))[1] for row in filings)
        state = {"passed": 0, "work": 0, "chunks": 0, "seconds": 0.0, "shown": time.monotonic()}
        for number, row in enumerate(filings, 1):
            rows = await load_chunks(connection, str(row["filing_id"]))
            await connection.rollback()       # ne garde pas une transaction ouverte pendant le calcul
            ready = characters(rows) - characters(indexer.missing(rows))
            state["passed"] += ready
            clock = time.monotonic()

            def progress(batch, number=number, row=row):
                nonlocal clock
                now = time.monotonic()
                state["seconds"] += now - clock
                clock = now
                state["work"] += characters(batch)
                state["passed"] += characters(batch)
                state["chunks"] += len(batch)
                if now - state["shown"] >= 30:
                    state["shown"] = now
                    left = (total - state["passed"]) / state["work"] * state["seconds"]
                    say(f"[{number}/{len(filings)}] {row['form_type']} {row['accession_number']} | "
                        f"{100 * state['passed'] / total:.1f} % | reste environ {duration(left)}")

            indexer.index(rows, progress)
        return {**state, "all_chunks": sum(count for count, _ in size_of.values())}

    indexer = Indexer(settings)
    indexer.prepare()
    return run_async(work)


def summary(results: list[tuple[dict[str, Any], Result]]) -> list[str]:
    lines = []
    for row, result in results:
        kinds = Counter(chunk.kind for chunk in result.chunks)
        lines.append(f"{row['form_type']} {row['name']} {row['accession_number']} : {len(result.chunks)} chunks "
                     f"({kinds['text']} textes, {kinds['table']} tableaux, {kinds['image']} images)")
        for reason, count in Counter(item.reason for item in result.excluded).most_common():
            lines.append(f"    enlevé : {count} × {reason}")
    return lines
