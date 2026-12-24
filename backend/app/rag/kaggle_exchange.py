"""Échange avec Kaggle : les textes partent, les vecteurs reviennent.

L'identifiant d'un chunk dépend de son texte. Un vecteur ne peut donc pas être rangé avec un autre texte.
"""
from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np

from .config import SearchSettings
from .database import fetch, list_filings, load_chunks, run_async
from .indexing import Indexer
from .vector_store import VectorStore

Say = Callable[[str], None]
SOURCE_MODELS = {"qwen3-embedding:0.6b": "Qwen/Qwen3-Embedding-0.6B"}   # nom Ollama -> modèle d'origine
REFERENCES = 20


def text_of(row: dict[str, Any]) -> str:
    """Le texte encodé : le même que celui du calcul local."""
    return f"{row['context']}\n{row['content']}"


def export_chunks(settings: SearchSettings, target: Path, say: Say) -> int:
    """Écrit les chunks qui n'ont pas encore de vecteur, avec 20 vecteurs du PC pour comparer."""
    async def work(connection):
        return await fetch(connection, "SELECT id, context, content FROM chunks ORDER BY id")

    rows = run_async(work)
    store = VectorStore(settings)
    done = store.existing([str(row["id"]) for row in rows]) if store.exists() else set()
    todo = [row for row in rows if str(row["id"]) not in done]
    say(f"{len(rows)} chunks dans Postgres, {len(done)} ont déjà leur vecteur, {len(todo)} à calculer.")
    if not todo:
        return 0

    # Des textes courts, moyens et longs, répartis sur tout le fichier.
    by_length = sorted(todo, key=lambda row: len(row["content"]))
    count = min(REFERENCES, len(by_length))
    sample = [by_length[round(i * (len(by_length) - 1) / max(1, count - 1))] for i in range(count)]
    say(f"Calcul de {count} vecteurs sur ce PC, pour comparer avec Kaggle...")
    indexer = Indexer(settings)
    references = [{"text": text_of(row), "vector": indexer.embed([text_of(row)])[0]} for row in sample]

    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("reglages.json", json.dumps({
            "model": SOURCE_MODELS[settings.embedding_model], "max_tokens": settings.context_tokens,
            "chunks": len(todo), "references": references}))
        with archive.open("chunks.jsonl", "w") as raw, io.TextIOWrapper(raw, encoding="utf-8", newline="\n") as file:
            for row in todo:
                file.write(json.dumps({"id": str(row["id"]), "text": text_of(row)}, ensure_ascii=False) + "\n")
    return len(todo)


def read_vectors(path: Path, model: str) -> Iterator[tuple[list[str], np.ndarray]]:
    """Lit un fichier rapporté de Kaggle et refuse ce qui est abîmé ou calculé avec un autre modèle."""
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.endswith(".npz")]
        if not names:
            raise ValueError(f"{path.name} ne contient aucun vecteur.")
        for name in names:
            with np.load(io.BytesIO(archive.read(name)), allow_pickle=False) as part:
                ids, vectors, found = part["ids"].tolist(), part["vectors"].astype(np.float32), str(part["model"])
            if found != model:
                raise ValueError(f"{path.name} vient du modèle {found}, il faut {model}.")
            norms = np.linalg.norm(vectors, axis=1)
            if len(ids) != len(vectors) or not np.isfinite(vectors).all() or np.abs(norms - 1).max(initial=0) > 0.01:
                raise ValueError(f"{path.name} contient des vecteurs abîmés ({name}).")
            yield ids, vectors


def import_vectors(settings: SearchSettings, paths: list[Path], say: Say) -> dict[str, int]:
    model = SOURCE_MODELS[settings.embedding_model]
    vectors: dict[str, np.ndarray] = {}
    for path in paths:
        before = len(vectors)
        for ids, values in read_vectors(path, model):
            vectors.update(zip(ids, values))
        say(f"{path.name} : {len(vectors) - before} vecteurs lus")
    store = VectorStore(settings)
    store.prepare(len(next(iter(vectors.values()))))

    async def work(connection):
        filings = await list_filings(connection)
        added = missing = total = 0
        for number, filing in enumerate(filings, 1):
            rows = await load_chunks(connection, str(filing["filing_id"]))
            total += len(rows)
            existing = store.existing([str(row["id"]) for row in rows])
            todo = [row for row in rows if str(row["id"]) not in existing]
            ready = [row for row in todo if str(row["id"]) in vectors]
            missing += len(todo) - len(ready)
            for start in range(0, len(ready), 128):
                batch = ready[start:start + 128]
                store.add(batch, [vectors[str(row["id"])].tolist() for row in batch])
            added += len(ready)
            if rows:
                store.remove_outdated(str(filing["filing_id"]), [str(row["id"]) for row in rows])
            if number % 25 == 0 or number == len(filings):
                say(f"[{number}/{len(filings)}] {added} vecteurs ajoutés dans Qdrant")
        return {"total": total, "added": added, "missing": missing}

    return {**run_async(work), "stored": store.count()}
