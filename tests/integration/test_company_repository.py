import asyncio

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import engine
from app.models.company import Company
from app.repositories.company_repository import (
    CompanyRepository,
)
from app.ingestion.sec.company_discovery import (
    CompanyRecord,
)


async def run_repository_test():
    try:
        async with AsyncSession(engine) as session:
            repository = CompanyRepository(session)

            try:
                company = CompanyRecord(
                    cik="0000320193",
                    ticker="AAPL",
                    name="Apple Inc.",
                )

                await repository.upsert_many([company])
                await repository.upsert_many([company])

                result = await session.execute(
                    select(func.count())
                    .select_from(Company)
                    .where(Company.cik == company.cik)
                )

                assert result.scalar_one() == 1

                updated_company = CompanyRecord(
                    cik="0000320193",
                    ticker="AAPL",
                    name="Apple Inc. Updated",
                )

                await repository.upsert_many(
                    [updated_company]
                )

                result = await session.execute(
                    select(Company.name)
                    .where(Company.cik == company.cik)
                )

                assert (
                    result.scalar_one()
                    == "Apple Inc. Updated"
                )

            finally:
                await session.rollback()

    finally:
        await engine.dispose()


def test_company_upsert():
    asyncio.run(
        run_repository_test(),
        loop_factory=asyncio.SelectorEventLoop,
    )