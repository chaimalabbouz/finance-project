"""Optional real SEC smoke test; no DB or MinIO writes."""
import os
from pathlib import Path

import pytest

from app.ingestion.sec.filing_download import get_streaming_client, validate_file, sha256_file
from app.ingestion.sec.filing_index import fetch_index


@pytest.mark.skipif(os.getenv("RUN_SEC_LIVE") != "1", reason="Explicit real SEC access required")
def test_real_filing_index_and_download(tmp_path: Path):
    cik = "0000320193"
    accession = "0000320193-25-000079"
    name = "aapl-20250927.htm"
    with get_streaming_client() as client:
        _, _, entries = fetch_index(client, cik, accession, name)
        primary = next(e for e in entries if e.role == "primary")
        assert primary.selected
        assert any(e.sec_type.startswith("EX-21") for e in entries)
        destination = tmp_path / "report.htm"
        sha, size = client.stream_to(primary.url, destination)
        assert size > 1000
        assert validate_file(destination, name) == "text/html"
        assert sha256_file(destination) == sha
