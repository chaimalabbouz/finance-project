"""Collection Qdrant : un vecteur de sens et un vecteur de mots-clés par chunk."""
from __future__ import annotations

from typing import Any

from qdrant_client import QdrantClient, models

from .config import SearchSettings
from .keywords import document_vector

DENSE, SPARSE = "sens", "mots"
INDEXES = {
    "filing_id": models.PayloadSchemaType.KEYWORD, "cik": models.PayloadSchemaType.KEYWORD,
    "form_type": models.PayloadSchemaType.KEYWORD, "fiscal_period": models.PayloadSchemaType.KEYWORD,
    "kind": models.PayloadSchemaType.KEYWORD, "fiscal_year": models.PayloadSchemaType.INTEGER,
}


class VectorStore:
    def __init__(self, settings: SearchSettings) -> None:
        self.settings = settings
        self.name = settings.collection
        self.client = QdrantClient(url=settings.qdrant_url, timeout=60)

    def exists(self) -> bool:
        return self.client.collection_exists(self.name)

    def count(self) -> int:
        return self.client.count(self.name, exact=True).count if self.exists() else 0

    def prepare(self, size: int) -> None:
        if self.exists():
            current = self.client.get_collection(self.name).config.params.vectors[DENSE].size
            if current != size:
                raise ValueError(f"La collection {self.name} attend {current} nombres par vecteur, le modèle en donne {size}.")
        else:
            self.client.create_collection(
                self.name,
                vectors_config={DENSE: models.VectorParams(size=size, distance=models.Distance.COSINE)},
                sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
            )
        for field, kind in INDEXES.items():        # sans effet si l'index existe déjà
            self.client.create_payload_index(self.name, field, kind, wait=True)

    def existing(self, ids: list[str]) -> set[str]:
        found: set[str] = set()
        for start in range(0, len(ids), 500):
            found.update(str(point.id) for point in self.client.retrieve(
                self.name, ids[start:start + 500], with_payload=False, with_vectors=False))
        return found

    def add(self, rows: list[dict[str, Any]], vectors: list[list[float]]) -> None:
        self.client.upsert(self.name, wait=True, points=[
            models.PointStruct(
                id=str(row["id"]),
                vector={DENSE: vector, SPARSE: document_vector(f"{row['context']}\n{row['content']}")},
                payload={**row["metadata"], "filing_id": str(row["filing_id"]), "document_id": str(row["document_id"]),
                         "kind": row["kind"], "section": row["section"], "title": row["title"],
                         "context": row["context"], "content": row["content"]},
            ) for row, vector in zip(rows, vectors, strict=True)])

    def remove_outdated(self, filing_id: str, keep: list[str]) -> None:
        """Enlève les vecteurs d'un ancien découpage du même filing."""
        self.client.delete(self.name, wait=True, points_selector=models.FilterSelector(filter=models.Filter(
            must=[models.FieldCondition(key="filing_id", match=models.MatchValue(value=filing_id))],
            must_not=[models.HasIdCondition(has_id=keep)] if keep else None)))

    def search(self, dense: list[float] | None, sparse: models.SparseVector | None,
               filters: dict[str, list[Any]], limit: int) -> list[models.ScoredPoint]:
        """Recherche hybride : les deux classements sont fusionnés par Qdrant (RRF)."""
        condition = models.Filter(must=[
            models.FieldCondition(key=key, match=models.MatchAny(any=values)) for key, values in filters.items() if values])
        searches = [(vector, name) for vector, name in ((dense, DENSE), (sparse, SPARSE)) if vector is not None]
        if not searches:
            return []
        if len(searches) == 1:
            query, using = searches[0]
            return self.client.query_points(self.name, query=query, using=using, query_filter=condition,
                                            limit=limit, with_payload=True).points
        return self.client.query_points(
            self.name, limit=limit, with_payload=True, query=models.FusionQuery(fusion=models.Fusion.RRF),
            prefetch=[models.Prefetch(query=query, using=using, filter=condition,
                                      limit=max(limit, self.settings.candidates)) for query, using in searches]).points
