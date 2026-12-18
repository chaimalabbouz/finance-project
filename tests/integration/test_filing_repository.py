"""Requires the existing local PostgreSQL and seeded AAPL; rolls back all writes."""
import asyncio
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import engine
from app.models.company import Company
from app.models.document import Document
from app.models.filing import Filing
from app.ingestion.sec.filing_discovery import Registrant, FilingRecord, archive_base
from app.ingestion.sec.filing_index import FileEntry
from app.repositories.filing_repository import FilingRepository

ACC = "0000320193-99-999999"


async def exercise():
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            try:
                company = (await session.scalars(select(Company).where(Company.ticker == "AAPL"))).one()
                assert not (await session.scalars(select(Filing).where(Filing.accession_number == ACC))).first()
                registrant = Registrant(company.id, company.cik, "AAPL")
                row = FilingRecord(ACC, "10-K", date(2025, 10, 31), date(2025, 9, 27), "test.htm",
                                   None, "", {}, 2025, "FY")
                repo = FilingRepository(session)
                await repo.upsert_filings(registrant, [row], ["test/snapshot"])
                await repo.upsert_filings(registrant, [row], ["test/snapshot"])
                filing = (await session.scalars(select(Filing).where(Filing.accession_number == ACC))).one()
                entry = FileEntry("test.htm", "10-K", "test", archive_base(company.cik, ACC) + "test.htm",
                                  100, "primary", True, "test")
                await repo.register_entries(filing, company.cik, [entry])
                await repo.register_entries(filing, company.cik, [entry])
                assert (await session.scalar(select(func.count()).select_from(Document).where(Document.filing_id == filing.id))) == 1
            finally:
                await session.rollback()
        async with AsyncSession(engine) as session:
            assert not (await session.scalars(select(Filing).where(Filing.accession_number == ACC))).first()
    finally:
        await engine.dispose()


def test_filing_and_document_idempotence():
    asyncio.run(exercise(), loop_factory=asyncio.SelectorEventLoop)
