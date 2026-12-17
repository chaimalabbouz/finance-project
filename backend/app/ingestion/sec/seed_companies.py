import asyncio
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import engine
from app.ingestion.sec.client import get_sec_client
from app.ingestion.sec.company_discovery import (
    CompanyCatalog,
    CompanyDiscovery,
    CompanyRecord,
)
from app.ingestion.sec.universe import TARGET_TICKERS
from app.repositories.company_repository import (
    CompanyRepository,
)
from app.storage.object_storage import get_storage


logger = logging.getLogger(__name__)


def archive_catalog(catalog: CompanyCatalog) -> str:
    storage = get_storage()

    object_key = (
        "raw/company-discovery/"
        f"{catalog.sha256}/company_tickers.json"
    )

    with TemporaryDirectory() as directory:
        file_path = (
            Path(directory) / "company_tickers.json"
        )

        file_path.write_bytes(catalog.raw_content)

        storage.upload_file(
            file_path=file_path,
            object_name=object_key,
            content_type="application/json",
        )

    logger.info("SEC catalog archived: %s", object_key)

    return object_key


async def persist_companies(
    companies: tuple[CompanyRecord, ...],
) -> None:
    try:
        async with AsyncSession(engine) as session:
            async with session.begin():
                repository = CompanyRepository(session)

                await repository.upsert_many(companies)

    finally:
        await engine.dispose()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    with get_sec_client() as client:
        discovery = CompanyDiscovery(client)

        catalog = discovery.fetch(TARGET_TICKERS)

    archive_catalog(catalog)

    asyncio.run(
        persist_companies(catalog.companies),
        loop_factory=asyncio.SelectorEventLoop,
    )

    for company in catalog.companies:
        logger.info(
            "Company synchronized: %s | %s | %s",
            company.ticker,
            company.cik,
            company.name,
        )

    logger.info(
        "%s companies synchronized successfully.",
        len(catalog.companies),
    )


if __name__ == "__main__":
    main()