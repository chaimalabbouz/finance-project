import pytest
from PIL import Image

from app.ingestion.sec.filing_download import (
    validate_file,
    FileValidationError,
)


@pytest.mark.parametrize(
    "actual_format,filename,expected_mime",
    [
        ("PNG", "image.jpg", "image/png"),
        ("JPEG", "image.jpg", "image/jpeg"),
        ("JPEG", "image.png", "image/jpeg"),
        ("GIF", "image.jpg", "image/gif"),
    ],
)
def test_image_format_detection(
    tmp_path, actual_format, filename, expected_mime
):
    path = tmp_path / filename
    Image.new("RGB", (20, 20)).save(
        path, format=actual_format
    )

    assert validate_file(path, filename) == expected_mime


def test_fake_image_rejected(tmp_path):
    path = tmp_path / "fake.jpg"
    path.write_bytes(b"<html>Not an image</html>")

    with pytest.raises(FileValidationError):
        validate_file(path, path.name)


def test_unsupported_image_format(tmp_path):
    path = tmp_path / "image.jpg"
    Image.new("RGB", (20, 20)).save(path, format="BMP")

    with pytest.raises(FileValidationError):
        validate_file(path, path.name)
