import os

import pytest

from app.ingestion.sec.client import get_sec_client


@pytest.mark.skipif(
    os.getenv("RUN_SEC_LIVE") != "1",
    reason="Live SEC tests require explicit activation.",
)
def test_sec_real_connection():
    url = (
        "https://data.sec.gov/submissions/"
        "CIK0000320193.json"
    )

    with get_sec_client() as client:
        data = client.get_json(url)

    assert int(data["cik"]) == 320193
    assert "Apple" in data["name"]
    assert "filings" in data
    assert "recent" in data["filings"]

    print(f"Company: {data['name']}")
    print(f"CIK: {data['cik']}")
    print("SEC EDGAR connection successful!")