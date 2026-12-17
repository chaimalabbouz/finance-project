from dataclasses import asdict
from collections.abc import Sequence

from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.company import Company
from app.ingestion.sec.company_discovery import CompanyRecord


class CompanyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_many(
        self,
        companies: Sequence[CompanyRecord],
    ) -> None:

        if not companies:
            return

        statement = insert(Company).values(
            [asdict(company) for company in companies]
        )

        statement = statement.on_conflict_do_update(
            index_elements=[Company.cik],
            set_={
                "name": statement.excluded.name,
                "ticker": statement.excluded.ticker,
            },
            where=or_(
                Company.name.is_distinct_from(
                    statement.excluded.name
                ),
                Company.ticker.is_distinct_from(
                    statement.excluded.ticker
                ),
            ),
        )

        await self.session.execute(statement)