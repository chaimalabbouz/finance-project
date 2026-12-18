"""Bounded streaming acquisition, validation and content hashing."""

from __future__ import annotations

import hashlib
import logging
import os
import warnings
from dataclasses import dataclass
from pathlib import Path

import httpx
from dotenv import load_dotenv
from lxml import etree, html
from PIL import Image

from app.ingestion.sec.client import SecClient, RETRYABLE_STATUS_CODES

LOG = logging.getLogger(__name__)
MAX_FILE_BYTES = 100 * 1024 * 1024


class FileValidationError(ValueError):
    pass


@dataclass(frozen=True)
class DownloadResult:
    sha256: str
    size: int
    mime_type: str


class StreamingSecClient(SecClient):
    """Extend the existing SEC client and reuse its URL checks and rate limiter.
    No redirect, temporary file removed on failure; retry restarts from byte zero.
    """

    def stream_to(
        self,
        url: str,
        destination: Path,
        max_bytes: int = MAX_FILE_BYTES,
    ) -> tuple[str, int]:

        target = self._validate_url(url)

        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive.")

        partial = destination.with_name(destination.name + ".part")

        for attempt in range(self.max_retries + 1):
            self.rate_limiter.acquire()

            try:
                with self._client.stream("GET", target) as response:

                    if (
                        response.status_code in RETRYABLE_STATUS_CODES
                        and attempt < self.max_retries
                    ):
                        base = 5 if response.status_code == 429 else 1

                        delay = max(
                            min(base * 2 ** attempt, 30),
                            self._retry_after(response),
                        )

                        if delay > 60:
                            response.raise_for_status()

                        LOG.warning(
                            "SEC streaming HTTP %s; retry in %ss",
                            response.status_code,
                            delay,
                        )

                    else:
                        response.raise_for_status()

                        length = response.headers.get("Content-Length")

                        if (
                            length
                            and length.isdigit()
                            and int(length) > max_bytes
                            and not response.headers.get("Content-Encoding")
                        ):
                            raise FileValidationError(
                                "Declared Content-Length exceeds limit."
                            )

                        digest = hashlib.sha256()
                        size = 0

                        with partial.open("wb") as output:
                            for chunk in response.iter_bytes(
                                chunk_size=65536
                            ):
                                size += len(chunk)

                                if size > max_bytes:
                                    raise FileValidationError(
                                        "Decoded response exceeds size limit."
                                    )

                                digest.update(chunk)
                                output.write(chunk)

                        if size == 0:
                            raise FileValidationError("Empty response.")

                        partial.replace(destination)

                        return digest.hexdigest(), size

                self._sleep(delay)

            except (
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
            ):
                if attempt == self.max_retries:
                    raise

                LOG.warning(
                    "SEC stream interrupted; retry from beginning."
                )

                self._sleep(min(2 ** attempt, 30))

            finally:
                partial.unlink(missing_ok=True)

        raise RuntimeError("Unexpected retry state.")


def get_streaming_client() -> StreamingSecClient:

    load_dotenv()

    return StreamingSecClient(
        user_agent=os.environ["SEC_USER_AGENT"],
        requests_per_second=float(
            os.getenv("SEC_REQUESTS_PER_SECOND", "5")
        ),
        max_retries=int(
            os.getenv("SEC_MAX_RETRIES", "3")
        ),
    )


def sha256_file(path: Path) -> str:

    digest = hashlib.sha256()

    with path.open("rb") as data:
        for block in iter(lambda: data.read(65536), b""):
            digest.update(block)

    return digest.hexdigest()


def validate_file(path: Path, filename: str) -> str:
    """Structural checks; does not execute HTML or external XML entities."""

    ext = Path(filename).suffix.lower()

    with path.open("rb") as data:
        prefix = data.read(16384)

    if not prefix.strip():
        raise FileValidationError("Empty file.")

    head = prefix.lower()

    # Detect SEC blocking pages.

    if any(
        word in head
        for word in (
            b"request rate threshold exceeded",
            b"undeclared automated tool",
            b"<title>access denied",
            b"your request originates from an undeclared automated tool",
        )
    ):
        raise FileValidationError(
            "SEC block page masquerading as a document."
        )

    # HTML / Inline XBRL validation.

    if ext in {".html", ".htm", ".xhtml"}:

        if b"<html" not in head and b"<!doctype html" not in head:
            raise FileValidationError("Expected an HTML document.")

        tree = html.parse(
            str(path),
            parser=html.HTMLParser(
                no_network=True,
                recover=True,
            ),
        )

        title = " ".join(
            tree.xpath("//title/text()")
        ).strip().lower()

        if title in {
            "access denied",
            "not found",
            "forbidden",
            "error",
            "page not found",
        }:
            raise FileValidationError(
                "HTTP error page returned instead of filing."
            )

        return "text/html"

    # XML / XBRL validation.

    if ext in {".xml", ".xsd"}:

        try:
            tree = etree.parse(
                str(path),
                parser=etree.XMLParser(
                    resolve_entities=False,
                    no_network=True,
                    load_dtd=False,
                    huge_tree=False,
                ),
            )

        except etree.XMLSyntaxError as exc:
            raise FileValidationError(
                "Malformed XML."
            ) from exc

        if tree.docinfo.doctype:
            raise FileValidationError(
                "DTD is not allowed in SEC XML."
            )

        root = etree.QName(tree.getroot()).localname

        if (
            (ext == ".xsd" and root != "schema")
            or (
                ext == ".xml"
                and root not in {"linkbase", "xbrl"}
            )
        ):
            raise FileValidationError(
                f"Unexpected XBRL root: {root}"
            )

        return "application/xml"

    # PDF validation.

    if ext == ".pdf":

        if not prefix.startswith(b"%PDF-"):
            raise FileValidationError(
                "Invalid PDF signature."
            )

        return "application/pdf"

    # Image validation using the actual detected format.

    if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:

        types = {
            ".png": "PNG",
            ".jpg": "JPEG",
            ".jpeg": "JPEG",
            ".gif": "GIF",
            ".webp": "WEBP",
        }

        mime_types = {
            "PNG": "image/png",
            "JPEG": "image/jpeg",
            "GIF": "image/gif",
            "WEBP": "image/webp",
        }

        allowed_formats = sorted(set(types.values()))

        try:
            with warnings.catch_warnings():

                warnings.simplefilter(
                    "error",
                    Image.DecompressionBombWarning,
                )

                with Image.open(
                    path,
                    formats=allowed_formats,
                ) as image:

                    detected_format = image.format

                    if detected_format not in mime_types:
                        raise FileValidationError(
                            f"Unsupported image format: {detected_format}"
                        )

                    if detected_format != types[ext]:

                        LOG.warning(
                            "Image format mismatch: %s - "
                            "expected %s, detected %s",
                            filename,
                            types[ext],
                            detected_format,
                        )

                    image.verify()

        except (
            OSError,
            Image.DecompressionBombWarning,
            Image.DecompressionBombError,
        ) as exc:

            raise FileValidationError(
                "Invalid or oversized image."
            ) from exc

        return mime_types[detected_format]

    # Plain text validation.

    if ext == ".txt":

        if b"\x00" in prefix:
            raise FileValidationError(
                "Binary data instead of text."
            )

        return "text/plain"

    raise FileValidationError(
        f"Unsupported document extension: {ext}"
    )