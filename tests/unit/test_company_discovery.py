import hashlib

import httpx
import pytest

from app.ingestion.sec.client import SecClient
from app.ingestion.sec.company_discovery import (
    CompanyDiscovery,
    CompanyDiscoveryError,
    discover_companies,
    normalize_cik,
)


SAMPLE_PAYLOAD = {
    "0": {
        "cik_str": 320193,
        "ticker": "AAPL",
        "title": "Apple Inc.",
    },
    "1": {
        "cik_str": 789019,
        "ticker": "MSFT",
        "title": "Microsoft Corp.",
    },
}


def test_normalize_cik():
    assert normalize_cik(320193) == "0000320193"
    assert normalize_cik("0000320193") == "0000320193"


@pytest.mark.parametrize(
    "value",
    ["abc", -1, 0, True, "12345678901"],
)
def test_invalid_cik(value):
    with pytest.raises(CompanyDiscoveryError):
        normalize_cik(value)


def test_discover_selected_companies():
    companies = discover_companies(
        SAMPLE_PAYLOAD,
        ("AAPL", "MSFT"),
    )

    assert len(companies) == 2
    assert companies[0].ticker == "AAPL"
    assert companies[0].cik == "0000320193"
    assert companies[1].ticker == "MSFT"


def test_missing_company():
    with pytest.raises(CompanyDiscoveryError):
        discover_companies(
            SAMPLE_PAYLOAD,
            ("UNKNOWN",),
        )


def test_duplicate_requested_ticker():
    with pytest.raises(CompanyDiscoveryError):
        discover_companies(
            SAMPLE_PAYLOAD,
            ("AAPL", "AAPL"),
        )


def test_duplicate_cik():
    payload = {
        "0": {
            "cik_str": 1652044,
            "ticker": "GOOG",
            "title": "Alphabet Inc.",
        },
        "1": {
            "cik_str": 1652044,
            "ticker": "GOOGL",
            "title": "Alphabet Inc.",
        },
    }

    with pytest.raises(CompanyDiscoveryError):
        discover_companies(
            payload,
            ("GOOG", "GOOGL"),
        )


def test_fetch_company_catalog():
    def handler(request):
        return httpx.Response(
            200,
            json=SAMPLE_PAYLOAD,
        )

    with SecClient(
        user_agent="FinGraph Test test@example.com",
        transport=httpx.MockTransport(handler),
    ) as client:

        catalog = CompanyDiscovery(client).fetch(
            ("AAPL", "MSFT"),
        )

    assert len(catalog.companies) == 2

    assert catalog.sha256 == hashlib.sha256(
        catalog.raw_content
    ).hexdigest()