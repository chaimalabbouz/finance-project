from unittest.mock import Mock

from minio import Minio

from app.storage.object_storage import ObjectStorage


def test_check_connection():
    client = Mock(spec=Minio)
    client.bucket_exists.return_value = True

    storage = ObjectStorage(client, "financial-corpus")

    assert storage.check_connection() is True

    client.bucket_exists.assert_called_once_with(
        bucket_name="financial-corpus"
    )


def test_upload_file(tmp_path):
    client = Mock(spec=Minio)
    storage = ObjectStorage(client, "financial-corpus")

    file_path = tmp_path / "report.html"
    file_path.write_text("<html>Financial report</html>")

    storage.upload_file(
        file_path,
        "raw/report.html",
        "text/html",
    )

    client.fput_object.assert_called_once_with(
        bucket_name="financial-corpus",
        object_name="raw/report.html",
        file_path=str(file_path),
        content_type="text/html",
    )