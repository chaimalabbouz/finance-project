"""SEC submissions discovery. Periods are anchored to the actual 10-K report dates."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

import httpx

SEC_DATA = "https://data.sec.gov/submissions/"
SEC_ARCHIVES = "https://www.sec.gov/Archives/edgar/data/"
FISCAL_YEARS = tuple(range(2022, 2026))
CORE_FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}
MATERIAL_8K_ITEMS = {"1.01", "1.02", "2.01", "2.02", "2.05", "2.06", "5.02"}
# Documented SEC successor 8-K: https://www.sec.gov/Archives/edgar/data/2115436/000119312526291990/d71068d8k12b.htm
HISTORICAL_REGISTRANTS = {
    "XOM": ("0002115436", "0000034088", "Exxon Mobil Corporation"),
}


class DiscoveryError(ValueError):
    """Inconsistent or incomplete SEC source data."""


class Client(Protocol):
    def get(self, url: str) -> httpx.Response: ...


def checked_cik(value: object) -> str:
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,10}", text) or int(text) == 0:
        raise DiscoveryError(f"Invalid CIK: {value!r}")
    return text.zfill(10)


def checked_accession(value: object) -> str:
    text = str(value)
    if not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", text):
        raise DiscoveryError(f"Invalid accession: {value!r}")
    return text


def checked_filename(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,240}", value) or value in {".", ".."}:
        raise DiscoveryError(f"Unsafe or unsupported SEC filename: {value!r}")
    return value


def archive_base(cik: str, accession: str) -> str:
    return f"{SEC_ARCHIVES}{int(checked_cik(cik))}/{checked_accession(accession).replace('-', '')}/"


def index_url(cik: str, accession: str) -> str:
    return archive_base(cik, accession) + checked_accession(accession) + "-index.htm"


@dataclass(frozen=True)
class Registrant:
    company_id: UUID
    cik: str
    ticker: str  # logical corpus ticker, not necessarily registrant's current ticker
    successor_cik: str | None = None


@dataclass(frozen=True)
class Snapshot:
    source_url: str
    content: bytes
    key: str


@dataclass(frozen=True)
class FilingRecord:
    accession: str
    form: str
    filing_date: date
    report_date: date | None
    primary_document: str
    accepted: datetime | None
    items: str
    raw: dict[str, Any]
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    amends_accession: str | None = None


def _date(value: object) -> date | None:
    if not value:
        return None
    if not isinstance(value, str):
        raise DiscoveryError("Invalid SEC date type.")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DiscoveryError(f"Invalid SEC date: {value}") from exc


def _accepted(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp if stamp.tzinfo is not None else None
    except ValueError:
        return None  # keep original in raw metadata; never guess timezone


def _records(columns: dict[str, Any]) -> list[FilingRecord]:
    required = ("accessionNumber", "form", "filingDate", "reportDate", "primaryDocument")
    if any(not isinstance(columns.get(k), list) for k in required):
        raise DiscoveryError("SEC submission columns are missing or invalid.")
    n = len(columns["accessionNumber"])
    if any(len(columns[k]) != n for k in required):
        raise DiscoveryError("Mismatched column lengths in SEC submission.")
    selected = []
    for i in range(n):
        form = columns["form"][i]
        if form not in CORE_FORMS | {"8-K", "8-K/A", "DEF 14A"}:
            continue
        raw = {k: v[i] for k, v in columns.items() if isinstance(v, list) and len(v) == n}
        fd = _date(raw["filingDate"])
        if fd is None:
            raise DiscoveryError("Missing filing date.")
        # Some empty primaryDocument values belong to non-document filings; these selected forms require a document.
        selected.append(FilingRecord(
            checked_accession(raw["accessionNumber"]), form, fd,
            _date(raw["reportDate"]), raw["primaryDocument"],
            _accepted(raw.get("acceptanceDateTime")), str(raw.get("items") or ""), raw,
        ))
    return selected


def _fetch_json(client: Client, cik: str, url: str) -> tuple[dict[str, Any], Snapshot]:
    content = client.get(url).content
    if len(content) > 64 * 1024 * 1024:
        raise DiscoveryError("Submission JSON exceeds size limit.")
    try:
        payload = json.loads(content)
    except (UnicodeDecodeError, ValueError) as exc:
        raise DiscoveryError("SEC returned an invalid submission JSON.") from exc
    if not isinstance(payload, dict):
        raise DiscoveryError("Unexpected SEC JSON structure.")
    sha = hashlib.sha256(content).hexdigest()
    name = checked_filename(url.rsplit("/", 1)[-1])
    return payload, Snapshot(url, content, f"raw/submissions/{cik}/{sha}/{name}")


def fetch_history(client: Client, cik: str, years: tuple[int, ...] = FISCAL_YEARS) -> tuple[list[FilingRecord], list[Snapshot], dict[str, Any]]:
    cik = checked_cik(cik)
    root, snap = _fetch_json(client, cik, SEC_DATA + f"CIK{cik}.json")
    if checked_cik(root.get("cik")) != cik:
        raise DiscoveryError("SEC returned an unexpected registrant.")
    section = root.get("filings")
    if not isinstance(section, dict):
        raise DiscoveryError("Missing filings object.")
    recent = section.get("recent")
    pages = section.get("files")
    if not isinstance(recent, dict) or not isinstance(pages, list):
        raise DiscoveryError("Invalid recent/history structure.")
    records = _records(recent)
    snapshots = [snap]
    lower = date(min(years) - 2, 1, 1)  # include preceding annual anchor
    seen_pages: set[str] = set()
    for page in pages:
        if not isinstance(page, dict):
            raise DiscoveryError("Invalid historical page descriptor.")
        end = _date(page.get("filingTo"))
        if end and end < lower:
            continue
        name = checked_filename(page.get("name"))
        if not re.fullmatch(rf"CIK{cik}-submissions-[0-9]+\.json", name):
            raise DiscoveryError(f"Unexpected historical filename: {name}")
        if name in seen_pages:
            continue
        seen_pages.add(name)
        payload, snapshot = _fetch_json(client, cik, SEC_DATA + name)
        records.extend(_records(payload))
        snapshots.append(snapshot)
    unique: dict[str, FilingRecord] = {}
    for row in records:
        previous = unique.get(row.accession)
        if previous and (previous.form, previous.report_date, previous.primary_document) != (row.form, row.report_date, row.primary_document):
            raise DiscoveryError(f"Conflicting accession records: {row.accession}")
        unique.setdefault(row.accession, row)
    meta = {k: root.get(k) for k in ("name", "sic", "sicDescription", "tickers", "exchanges", "fiscalYearEnd")}
    return list(unique.values()), snapshots, meta


def select_filings(records: list[FilingRecord], years: tuple[int, ...] = FISCAL_YEARS, *, include_8k: bool = True, include_proxy: bool = False) -> list[FilingRecord]:
    """Use actual annual reporting dates instead of filing-date years.

    FY labels initially use the year of the annual period-end; authoritative
    DocumentFiscalYearFocus is to be reconciled during iXBRL processing.
    """
    anchors: dict[int, date] = {}
    for row in records:
        if row.form == "10-K" and row.report_date:
            y = row.report_date.year
            if y not in range(min(years) - 1, max(years) + 1):
                continue
            if y in anchors and anchors[y] != row.report_date:
                raise DiscoveryError(f"Multiple different annual periods in {y}; review fiscal calendar.")
            anchors[y] = row.report_date

    windows = {y: (anchors[y - 1], anchors[y]) for y in years if y in anchors and y - 1 in anchors}
    for y, (start, end) in windows.items():
        if not 300 <= (end - start).days <= 400:
            raise DiscoveryError(f"Nonstandard fiscal period in {y}; requires review.")

    base_by_period: dict[tuple[str, date], list[str]] = {}
    for row in records:
        if row.form in {"10-K", "10-Q"} and row.report_date:
            base_by_period.setdefault((row.form, row.report_date), []).append(row.accession)

    selected = []
    for row in records:
        rd = row.report_date
        base = row.form.removesuffix("/A")
        fy = fp = None
        if base == "10-K" and rd and rd.year in years and anchors.get(rd.year) == rd:
            fy, fp = rd.year, "FY"
        elif base == "10-Q" and rd:
            for y, (previous, end) in windows.items():
                if previous < rd < end:
                    fy = y
                    q = round((rd - previous).days / 91.25)
                    fp = f"Q{q}" if q in (1, 2, 3) else None
                    break
        elif base == "8-K" and include_8k:
            item_codes = set(re.findall(r"\b\d\.\d{2}\b", row.items))
            if item_codes & MATERIAL_8K_ITEMS:
                event_date = rd or row.filing_date
                for y, (previous, end) in windows.items():
                    if previous < event_date <= end:
                        fy = y
                        break
        elif base == "DEF 14A" and include_proxy:
            for y, (previous, end) in windows.items():
                if previous < row.filing_date <= end:
                    fy = y
                    break
        if fy is None:
            continue

        try:
            checked_filename(row.primary_document)
        except DiscoveryError as exc:
            raise DiscoveryError(
                f"Invalid primary document for selected filing {row.accession}: {exc}"
            ) from exc
        originals = base_by_period.get((base, rd), []) if rd else []
        amends = originals[0] if row.form.endswith("/A") and len(originals) == 1 else None
        selected.append(replace(row, fiscal_year=fy, fiscal_period=fp, amends_accession=amends))
    return sorted(selected, key=lambda r: (r.report_date or r.filing_date, r.filing_date, r.accession))
