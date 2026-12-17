import hashlib
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import uuid4

import pytest

from app.storage.object_storage import (
    ObjectNotFoundError,
    get_storage,
)


def test_storage_connection():
    storage = get_storage()

    assert storage.check_connection() is True


def test_storage_lifecycle(tmp_path):
    storage = get_storage()

    original = tmp_path / "original.html"
    downloaded = tmp_path / "downloaded.html"

    original.write_bytes(
        b"<html>Financial report test</html>"
    )

    object_name = f"tests/{uuid4().hex}.html"

    try:
        storage.upload_file(
            original,
            object_name,
            "text/html",
        )

        storage.download_file(
            object_name,
            downloaded,
        )

        original_hash = hashlib.sha256(
            original.read_bytes()
        ).hexdigest()

        downloaded_hash = hashlib.sha256(
            downloaded.read_bytes()
        ).hexdigest()

        assert original_hash == downloaded_hash

        # Verify that anonymous access is denied.
        url = (
            f"http://127.0.0.1:9000/"
            f"{storage.bucket}/{object_name}"
        )

        with pytest.raises(HTTPError) as exc_info:
            with urlopen(url, timeout=5):
                pass

        assert exc_info.value.code == 403

    finally:
        storage.delete_file(object_name)

    # Verify that the deleted file no longer exists.
    with pytest.raises(ObjectNotFoundError):
        storage.download_file(
            object_name,
            tmp_path / "missing.html",
        )