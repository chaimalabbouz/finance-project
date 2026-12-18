"""Persistence against the user's existing Company, Filing, Document, IngestionJob models."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.company import Company
from app.models.filing import Filing
from app.models.document import Document
from app.models.ingestion_job import IngestionJob
from app.ingestion.sec.filing_discovery import (
    HISTORICAL_REGISTRANTS, Registrant, FilingRecord, archive_base, index_url,
)
from app.ingestion.sec.filing_index import FileEntry, POLICY_VERSION
from app.ingestion.sec.universe import TARGET_TICKERS


def prefix(cik: str, accession: str) -> str:
    # archive_base validates both identifiers before using them as object paths.
    archive_base(cik, accession)
    return f"raw/filings/{cik}/{accession}"


class FilingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def registrants(self, ticker: str | None = None) -> list[Registrant]:
        tickers = (ticker,) if ticker else TARGET_TICKERS
        companies = (await self.session.scalars(
            select(Company).where(Company.ticker.in_(tickers))
        )).all()
        result: list[Registrant] = []
        for target in tickers:
            matches = [c for c in companies if c.ticker == target]
            if len(matches) != 1:
                raise ValueError(f"Expected one current company for {target}; run company discovery.")
            current = matches[0]
            result.append(Registrant(current.id, current.cik, target))
            history = HISTORICAL_REGISTRANTS.get(target)
            if history and current.cik == history[0]:
                _, historical_cik, name = history
                stmt = insert(Company).values(cik=historical_cik, name=name, ticker=None, is_active=False)
                await self.session.execute(stmt.on_conflict_do_nothing(index_elements=[Company.cik]))
                historical = (await self.session.scalars(
                    select(Company).where(Company.cik == historical_cik)
                )).one()
                result.append(Registrant(historical.id, historical.cik, target, current.cik))
            elif history and current.cik != history[1]:
                raise ValueError(f"Unexpected successor CIK for {target}; review history mapping.")
        return result

    async def update_company(self, registrant: Registrant, metadata: dict) -> None:
        company = await self.session.get(Company, registrant.company_id)
        if company is None:
            raise ValueError("Company is missing.")
        if metadata.get("name"):
            company.name = str(metadata["name"])[:255]
        if metadata.get("sic") is not None:
            company.sic_code = str(metadata["sic"])[:10]
        if metadata.get("sicDescription"):
            company.sic_description = str(metadata["sicDescription"])[:255]
        tickers, exchanges = metadata.get("tickers"), metadata.get("exchanges")
        if isinstance(tickers, list) and isinstance(exchanges, list) and len(tickers) == len(exchanges):
            for symbol, exchange in zip(tickers, exchanges):
                if symbol == registrant.ticker and exchange:
                    company.exchange = str(exchange)[:50]
                    break

    async def upsert_filings(self, registrant: Registrant, rows: list[FilingRecord], snapshot_keys: list[str]) -> None:
        if not rows:
            return
        existing = {f.accession_number: f for f in (await self.session.scalars(
            select(Filing).where(Filing.accession_number.in_([r.accession for r in rows]))
        )).all()}
        for row in rows:
            metadata = {
                "sec": row.raw, "registrant_cik": registrant.cik,
                "target_ticker": registrant.ticker, "successor_cik": registrant.successor_cik,
                "submission_snapshot_keys": snapshot_keys, "amends_accession": row.amends_accession,
                "fiscal_year_source": "annual_report_date_anchor_pending_ixbrl_validation",
                "discovery_version": "sec-discovery-v1",
            }
            values = dict(
                company_id=registrant.company_id, accession_number=row.accession,
                form_type=row.form, filing_date=row.filing_date, report_date=row.report_date,
                acceptance_datetime=row.accepted, primary_document=row.primary_document,
                filing_url=index_url(registrant.cik, row.accession),
                is_amended=row.form.endswith("/A"), fiscal_year=row.fiscal_year,
                fiscal_period=row.fiscal_period,
            )
            filing = existing.get(row.accession)
            if filing is None:
                self.session.add(Filing(**values, raw_metadata=metadata))
            else:
                if filing.company_id != registrant.company_id:
                    raise ValueError(f"Accession associated with another registrant: {row.accession}")
                for key, value in values.items():
                    setattr(filing, key, value)
                filing.raw_metadata = {**(filing.raw_metadata or {}), **metadata}
        await self.session.flush()

    async def list_filings(self, ticker: str | None = None, accession: str | None = None, limit: int | None = None):
        query = (select(Filing, Company.cik)
                 .join(Company, Filing.company_id == Company.id)
                 .where(Filing.raw_metadata["discovery_version"].astext == "sec-discovery-v1")
                 .order_by(Filing.filing_date.desc(), Filing.accession_number))
        if ticker:
            query = query.where(Filing.raw_metadata["target_ticker"].astext == ticker)
        if accession:
            query = query.where(Filing.accession_number == accession)
        if limit is not None:
            query = query.limit(limit)
        return (await self.session.execute(query)).all()

    async def register_entries(self, filing: Filing, cik: str, entries: list[FileEntry]) -> None:
        for entry in entries:
            if not entry.selected:
                continue
            key = f"{prefix(cik, filing.accession_number)}/{entry.role}/{entry.filename}"
            stmt = insert(Document).values(
                company_id=filing.company_id, filing_id=filing.id,
                source_type="sec_edgar", corpus_type="public", status="discovered",
                title=(entry.description or entry.filename)[:512],
                original_filename=entry.filename, source_url=entry.url, storage_key=key,
                document_metadata={
                    "role": entry.role, "sec_type": entry.sec_type,
                    "selection_reason": entry.reason, "announced_size": entry.announced_size,
                    "policy_version": POLICY_VERSION, "registrant_cik": cik,
                },
            )
            # Stable storage_key is unique in the existing model: do not
            # reset statuses or overwrite downloaded metadata on reruns.
            await self.session.execute(stmt.on_conflict_do_nothing(index_elements=[Document.storage_key]))

    async def documents(self, filing_id: UUID) -> list[Document]:
        docs = list((await self.session.scalars(
            select(Document).where(
                Document.filing_id == filing_id, Document.source_type == "sec_edgar",
                Document.corpus_type == "public",
            )
        )).all())
        order = {"primary": 0, "exhibits": 1, "xbrl": 2, "images": 3}
        return sorted(docs, key=lambda d: (order.get((d.document_metadata or {}).get("role"), 99), d.original_filename or ""))

    async def start_job(self, kind: str, *, company_id=None, filing_id=None, total=0) -> UUID:
        job = IngestionJob(job_type=kind, status="running", company_id=company_id,
                           filing_id=filing_id, started_at=datetime.now(timezone.utc), items_total=total)
        self.session.add(job)
        await self.session.flush()
        identifier = job.id
        await self.session.commit()
        return identifier

    async def finish_job(self, job_id: UUID, *, total: int, succeeded: int, failed: int, error: str | None = None):
        job = await self.session.get(IngestionJob, job_id)
        if job is None:
            raise ValueError("Missing ingestion job.")
        job.items_total, job.items_succeeded, job.items_failed = total, succeeded, failed
        job.status = "failed" if failed or error else "succeeded"
        job.error_message = error[:2000] if error else None
        job.finished_at = datetime.now(timezone.utc)
        await self.session.commit()
