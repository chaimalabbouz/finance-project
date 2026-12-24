"""Lecture des fichiers rapportés de Kaggle, sans Qdrant ni Postgres."""
import io
import zipfile

import numpy as np
import pytest

from app.rag.kaggle_exchange import SOURCE_MODELS, read_vectors, text_of

MODEL = SOURCE_MODELS["qwen3-embedding:0.6b"]


def make_file(path, vectors, model=MODEL, ids=("a", "b")):
    part = io.BytesIO()
    np.savez(part, ids=np.array(ids), vectors=np.array(vectors, dtype=np.float16), model=np.array(model))
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("part_a.npz", part.getvalue())
    return path


def test_reads_vectors(tmp_path):
    [(ids, vectors)] = read_vectors(make_file(tmp_path / "vecteurs.zip", [[1, 0], [0.6, 0.8]]), MODEL)
    assert ids == ["a", "b"] and vectors.shape == (2, 2)


@pytest.mark.parametrize("change", [
    {"vectors": [[1, 0], [np.nan, 1]]},
    {"vectors": [[1, 0], [0, 0]]},
    {"vectors": [[1, 0]]},
    {"vectors": [[1, 0], [0, 1]], "model": "autre-modele"},
])
def test_refuses_damaged_vectors(tmp_path, change):
    with pytest.raises(ValueError):
        list(read_vectors(make_file(tmp_path / "vecteurs.zip", **change), MODEL))


def test_refuses_a_zip_without_vectors(tmp_path):
    with zipfile.ZipFile(tmp_path / "vecteurs.zip", "w") as archive:
        archive.writestr("autre.txt", "")
    with pytest.raises(ValueError, match="aucun vecteur"):
        list(read_vectors(tmp_path / "vecteurs.zip", MODEL))


def test_exported_text_is_the_text_encoded_locally():
    assert text_of({"context": "Apple 10-K 2023", "content": "Net sales"}) == "Apple 10-K 2023\nNet sales"
