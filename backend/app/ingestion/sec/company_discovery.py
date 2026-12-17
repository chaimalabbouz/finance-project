import hashlib
import json
from dataclasses import dataclass
from typing import Any

from app.ingestion.sec.client import SecClient
from app.ingestion.sec.universe import COMPANY_TICKERS_URL


class CompanyDiscoveryError(Exception):
    """Raised when company discovery fails."""


@dataclass(frozen=True, slots=True)
class CompanyRecord:
    cik: str
    ticker: str
    name: str


@dataclass(frozen=True, slots=True)
class CompanyCatalog:
    companies: tuple[CompanyRecord, ...]
    raw_content: bytes
    sha256: str
    source_url: str


def normalize_cik(value: int | str) -> str:
    if isinstance(value, bool):
        raise CompanyDiscoveryError("Invalid CIK.")

    cik = str(value).strip()

    if (
        not cik.isascii()
        or not cik.isdigit()
        or len(cik) > 10
        or int(cik) == 0
    ):
        raise CompanyDiscoveryError(
            f"Invalid CIK: {value}"
        )

    return cik.zfill(10)


def discover_companies(
    payload: dict[str, Any],
    tickers: tuple[str, ...],
) -> tuple[CompanyRecord, ...]:

    requested = tuple(
        ticker.strip().upper()
        for ticker in tickers
    )

    if not requested or any(not t for t in requested):
        raise CompanyDiscoveryError(
            "At least one valid ticker is required."
        )

    if len(requested) != len(set(requested)):
        raise CompanyDiscoveryError(
            "Duplicate tickers in configuration."
        )

    selected: dict[str, CompanyRecord] = {}

    for item in payload.values():
        if not isinstance(item, dict):
            continue

        ticker = str(
            item.get("ticker", "")
        ).strip().upper()

        if ticker not in requested:
            continue

        if ticker in selected:
            raise CompanyDiscoveryError(
                f"Ambiguous ticker: {ticker}"
            )

        try:
            cik = normalize_cik(item["cik_str"])
            name = item["title"]

        except KeyError as exc:
            raise CompanyDiscoveryError(
                f"Missing data for {ticker}"
            ) from exc

        if not isinstance(name, str) or not name.strip():
            raise CompanyDiscoveryError(
                f"Invalid company name for {ticker}"
            )

        selected[ticker] = CompanyRecord(
            cik=cik,
            ticker=ticker,
            name=name.strip(),
        )

    missing = set(requested) - set(selected)

    if missing:
        raise CompanyDiscoveryError(
            f"Companies not found: {sorted(missing)}"
        )

    records = tuple(
        selected[ticker]
        for ticker in requested
    )

    if len({record.cik for record in records}) != len(records):
        raise CompanyDiscoveryError(
            "Multiple selected tickers identify the same company."
        )

    return records


class CompanyDiscovery:
    def __init__(self, client: SecClient) -> None:
        self.client = client

    def fetch(
        self,
        tickers: tuple[str, ...],
    ) -> CompanyCatalog:

        response = self.client.get(
            COMPANY_TICKERS_URL
        )

        raw_content = response.content

        try:
            payload = json.loads(raw_content)
        except ValueError as exc:
            raise CompanyDiscoveryError(
                "Invalid SEC company catalog."
            ) from exc

        if not isinstance(payload, dict):
            raise CompanyDiscoveryError(
                "Unexpected SEC catalog structure."
            )

        companies = discover_companies(
            payload,
            tickers,
        )

        return CompanyCatalog(
            companies=companies,
            raw_content=raw_content,
            sha256=hashlib.sha256(
                raw_content
            ).hexdigest(),
            source_url=COMPANY_TICKERS_URL,
        )