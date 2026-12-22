"""Run versioned SEC document processing with bounded filing parallelism."""
from __future__ import annotations

import argparse
import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import importlib.metadata
import logging
import time
from pathlib import Path
from uuid import UUID, NAMESPACE_URL, uuid5

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.session import engine
from app.models.processing import (
    document_images,
    financial_facts,
    financial_table_rows,
    financial_tables,
    processed_documents,
    processing_runs,
)
from app.repositories.filing_repository import FilingRepository
from app.ingestion.sec.filing_index import POLICY_VERSION
from app.storage.object_storage import get_storage
from .contracts import Source, VERSION
from .images import GroqVisionController
from .pipeline import fingerprint, process_filing
from .run_policy import should_skip_existing

LOG = logging.getLogger(__name__)
Session = async_sessionmaker(engine, expire_on_commit=False)


def now():
    return datetime.now(timezone.utc)


def date_value(value):
    return date.fromisoformat(value[:10]) if value else None


def version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def duration(seconds):
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class ProgressTracker:
    """ETA compatible avec des filings terminés dans un ordre différent."""

    def __init__(self, total: int, workers: int):
        self.total = total
        self.workers = max(1, workers)
        self.started = time.monotonic()
        self.completed = 0
        self._lock = asyncio.Lock()

    async def finish(self, accession: str, status: str):
        async with self._lock:
            self.completed += 1
            elapsed = time.monotonic() - self.started
            average = elapsed / max(self.completed, 1)
            remaining = average * max(self.total - self.completed, 0) / self.workers
            LOG.info(
                "[%d/%d] %s: %s | elapsed=%s | ETA=%s",
                self.completed,
                self.total,
                accession,
                status,
                duration(elapsed),
                duration(remaining),
            )


async def save_result(run_id, filing_id, result):
    async with Session.begin() as session:
        for table in (
            document_images,
            financial_facts,
            financial_table_rows,
            financial_tables,
            processed_documents,
        ):
            await session.execute(delete(table).where(table.c.run_id == run_id))

        rows = [
            {
                "run_id": run_id,
                "document_id": UUID(item["document_id"]),
                "storage_key": item["storage_key"],
                "blocks": item["blocks"],
            }
            for item in result["documents"]
        ]
        if rows:
            await session.execute(insert(processed_documents), rows)

        table_records = [
            {
                "run_id": run_id,
                "table_id": table["table_id"],
                "document_id": UUID(table["document_id"]),
                "title": table["title"],
                "section": table["section"],
                "classification": table["classification"],
                "storage_key": table["storage_key"],
                "metadata": {key: value for key, value in table.items() if key != "rows"},
            }
            for table in result["tables"]
        ]
        if table_records:
            await session.execute(insert(financial_tables), table_records)

        for table in result["tables"]:
            rows = [
                {
                    "run_id": run_id,
                    "table_id": table["table_id"],
                    "row_index": index,
                    "row_data": row,
                }
                for index, row in enumerate(table["rows"])
            ]
            for offset in range(0, len(rows), 500):
                await session.execute(insert(financial_table_rows), rows[offset : offset + 500])

        rows = [
            {
                "run_id": run_id,
                "fact_key": fact["fact_key"],
                "filing_id": filing_id,
                "document_id": UUID(fact["source_document_id"]),
                "concept": fact["concept"],
                "concept_name": fact["concept_name"],
                "label": fact.get("label"),
                "entity": fact["entity"],
                "period_kind": fact["period_kind"],
                "period_start": date_value(fact["period_start"]),
                "period_end": date_value(fact["period_end"]),
                "unit": fact["unit"],
                "dimensions": fact["dimensions"],
                "value_numeric": Decimal(fact["value_numeric"])
                if fact["value_numeric"] is not None
                else None,
                "value_text": fact["value_text"],
                "is_nil": fact["is_nil"],
                "possible_conflict": fact["possible_conflict"],
                "metadata": fact,
            }
            for fact in result["facts"]
        ]
        for offset in range(0, len(rows), 500):
            await session.execute(insert(financial_facts), rows[offset : offset + 500])

        rows = [
            {
                "run_id": run_id,
                "image_id": item["image_id"],
                "document_id": UUID(item["document_id"]),
                "target_document_id": UUID(item["target_document_id"]),
                "section": item["section"],
                "image_type": item["image_type"],
                "relevant": item["relevant"],
                "sha256": item["sha256"],
                "storage_key": item["asset_key"],
                "metadata": item,
            }
            for item in result["images"]
        ]
        for offset in range(0, len(rows), 500):
            await session.execute(insert(document_images), rows[offset : offset + 500])

        await session.execute(
            update(processing_runs)
            .where(processing_runs.c.id == run_id)
            .values(
                status=result["report"]["completeness"],
                finished_at=now(),
                report_key=result["report_key"],
                details=result["report"],
            )
        )


async def _process_one(index, total, filing_id, cik, args, options, semaphore, tracker, storage):
    async with semaphore:
        run_id = None
        job_id = None
        accession = str(filing_id)
        LOG.info("[%d/%d] Starting filing_id=%s", index, total, filing_id)

        try:
            async with Session() as session:
                from app.models.filing import Filing

                filing = await session.get(Filing, filing_id)
                if filing is None:
                    raise ValueError(f"Filing not found: {filing_id}")
                docs = await FilingRepository(session).documents(filing_id)

                docs = [
                    doc
                    for doc in docs
                    if (doc.document_metadata or {}).get("policy_version") == POLICY_VERSION
                ]

                if not docs or not any(
                    (doc.document_metadata or {}).get("role") == "primary" for doc in docs
                ):
                    raise ValueError("No selected primary document")

                if any(
                    doc.status not in {"downloaded", "processing", "indexed", "processed"}
                    or not doc.sha256
                    or not doc.storage_key
                    for doc in docs
                ):
                    raise ValueError("Filing contains unacquired documents")

                sources = [
                    Source(
                        document_id=str(doc.id),
                        filing_id=str(filing_id),
                        accession=filing.accession_number,
                        cik=cik,
                        ticker=(filing.raw_metadata or {}).get("target_ticker"),
                        form_type=filing.form_type,
                        fiscal_year=filing.fiscal_year,
                        filename=doc.original_filename,
                        url=doc.source_url,
                        storage_key=doc.storage_key,
                        sha256=doc.sha256,
                        mime_type=doc.mime_type,
                        role=doc.document_metadata["role"],
                    )
                    for doc in docs
                ]
                company_id = filing.company_id
                accession = filing.accession_number

            fp = fingerprint(sources, options)
            run_id = uuid5(NAMESPACE_URL, VERSION + "/" + fp)

            async with Session.begin() as session:
                prior = (
                    await session.execute(
                        select(processing_runs).where(processing_runs.c.id == run_id)
                    )
                ).mappings().first()

                if prior and should_skip_existing(prior["status"], args.retry_review):
                    status = prior["status"]
                    LOG.info("%s: reused processing result (%s)", accession, status)
                    await tracker.finish(accession, "reused")
                    return status

                if prior:
                    await session.execute(
                        update(processing_runs)
                        .where(processing_runs.c.id == run_id)
                        .values(status="running", started_at=now(), finished_at=None, details={})
                    )
                else:
                    await session.execute(
                        insert(processing_runs).values(
                            id=run_id,
                            filing_id=filing_id,
                            fingerprint=fp,
                            version=VERSION,
                            status="running",
                            started_at=now(),
                            details={},
                        )
                    )

            async with Session() as session:
                job_id = await FilingRepository(session).start_job(
                    "sec_document_processing",
                    company_id=company_id,
                    filing_id=filing_id,
                    total=len(sources),
                )

            result = await asyncio.to_thread(process_filing, sources, storage, options)
            await save_result(run_id, filing_id, result)

            async with Session() as session:
                await FilingRepository(session).finish_job(
                    job_id,
                    total=len(sources),
                    succeeded=len(sources),
                    failed=0,
                    error=None,
                )

            status = result["report"]["completeness"]
            LOG.info(
                "%s: %s, documents=%s tables=%s images=%s facts=%s",
                accession,
                status,
                len(result["documents"]),
                len(result["tables"]),
                len(result["images"]),
                len(result["facts"]),
            )
            await tracker.finish(accession, status)
            return status

        except Exception as exc:
            LOG.error("%s: %s: %s", filing_id, type(exc).__name__, exc)

            if run_id:
                try:
                    async with Session.begin() as session:
                        await session.execute(
                            update(processing_runs)
                            .where(processing_runs.c.id == run_id)
                            .values(
                                status="failed",
                                finished_at=now(),
                                details={"error": type(exc).__name__ + ": " + str(exc)[:1000]},
                            )
                        )
                except Exception:
                    LOG.exception("Could not mark processing run as failed: %s", run_id)

            if job_id:
                try:
                    async with Session() as session:
                        await FilingRepository(session).finish_job(
                            job_id,
                            total=1,
                            succeeded=0,
                            failed=1,
                            error=str(exc),
                        )
                except Exception:
                    LOG.exception("Could not close failed ingestion job: %s", job_id)

            await tracker.finish(accession, "failed")
            return "failed"


async def process(args):
    # Même verrou PostgreSQL que l'acquisition : aucun changement du snapshot SEC
    # pendant le traitement. La connexion reste ouverte jusqu'à la fin du batch.
    async with engine.connect() as lock:
        got = (
            await lock.execute(text("SELECT pg_try_advisory_lock(82390431)"))
        ).scalar_one()
        await lock.commit()

        if not got:
            raise RuntimeError("SEC acquisition or processing already running")

        vision_controller = None
        try:
            storage = get_storage()

            async with Session() as session:
                # En mode pending-only, récupérer tous les candidats avant d'appliquer
                # --limit : sinon les filings déjà traités pourraient consommer la limite.
                selected = await FilingRepository(session).list_filings(
                    args.ticker,
                    args.accession,
                    None if args.pending_only else args.limit,
                )

                # Défense contre une éventuelle sélection contenant deux fois le même filing.
                unique = {}
                for filing, cik in selected:
                    unique.setdefault(filing.id, (filing.id, cik))
                filing_ids = list(unique.values())

                if args.pending_only:
                    existing_filing_ids = set(
                        (
                            await session.execute(
                                select(processing_runs.c.filing_id).distinct()
                            )
                        ).scalars().all()
                    )
                    before_filter = len(filing_ids)
                    filing_ids = [
                        item for item in filing_ids if item[0] not in existing_filing_ids
                    ]
                    LOG.info(
                        "Pending-only: excluded %d filings with an existing processing run",
                        before_filter - len(filing_ids),
                    )

                    # En pending-only, --limit s'applique après exclusion des filings traités.
                    if args.limit is not None:
                        filing_ids = filing_ids[: args.limit]

            if not filing_ids:
                message = (
                    "No matching unprocessed filings"
                    if args.pending_only
                    else "No matching filings"
                )
                raise ValueError(message)

            packages = [str(Path(path).resolve()) for path in args.taxonomy_package]
            package_hashes = {}
            for package in packages:
                path = Path(package)
                if not path.is_file():
                    raise ValueError(f"Taxonomy package missing: {path}")
                with path.open("rb") as handle:
                    package_hashes[package] = hashlib.file_digest(handle, "sha256").hexdigest()

            vision_mode = args.vision_mode or ("selective" if args.fast else "all")
            vision_model = None if vision_mode == "off" else args.vision_model
            cache_dir = None if args.no_image_cache else str(Path(args.image_cache_dir).resolve())

            if vision_model and vision_model.startswith("groq:"):
                vision_controller = GroqVisionController(
                    max_consecutive_errors=3,
                    min_interval_seconds=args.groq_min_interval,
                )

            options = {
                "ocr": not args.no_ocr,
                "vision_model": vision_model,
                "vision_mode": vision_mode,
                "require_xbrl_validation": args.require_xbrl_validation,
                "taxonomy_packages": packages,
                "taxonomy_hashes": package_hashes,
                "image_cache_dir": cache_dir,
                "verify_artifacts": not args.fast or args.verify_artifacts,
                # Objet partagé entre tous les workers ; exclu du fingerprint.
                "vision_controller": vision_controller,
                "dependencies": {
                    name: version(name)
                    for name in (
                        "lxml",
                        "pillow",
                        "pytesseract",
                        "arelle-release",
                        "httpx",
                        "groq",
                    )
                },
            }

            LOG.info(
                "Selected %d filings | workers=%d | OCR=%s | vision=%s | model=%s | "
                "artifact_readback=%s | image_cache=%s",
                len(filing_ids),
                args.workers,
                options["ocr"],
                vision_mode,
                vision_model or "off",
                options["verify_artifacts"],
                cache_dir or "off",
            )
            if vision_controller is not None:
                LOG.info(
                    "Groq controller: max_consecutive_errors=3 | min_interval=%.2fs | "
                    "SDK retries=0 | VLM calls serialized",
                    args.groq_min_interval,
                )

            semaphore = asyncio.Semaphore(args.workers)
            tracker = ProgressTracker(len(filing_ids), args.workers)
            results = await asyncio.gather(
                *(
                    _process_one(
                        index,
                        len(filing_ids),
                        filing_id,
                        cik,
                        args,
                        options,
                        semaphore,
                        tracker,
                        storage,
                    )
                    for index, (filing_id, cik) in enumerate(filing_ids, 1)
                )
            )

            failed = sum(status == "failed" for status in results)
            review = sum(status == "review_required" for status in results)
            if vision_controller is not None:
                LOG.info("Groq final state: %s", vision_controller.snapshot())

            LOG.info("Result: failures=%d, review_required=%d", failed, review)
            return 1 if failed else 2 if review else 0

        finally:
            if vision_controller is not None:
                vision_controller.close()
            await lock.execute(text("SELECT pg_advisory_unlock(82390431)"))
            await lock.commit()


async def run(args):
    try:
        return await process(args)
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticker")
    parser.add_argument("--accession")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--pending-only",
        action="store_true",
        help="Exclude every filing that already has any processing_run; apply --limit after filtering",
    )
    parser.add_argument("--workers", type=int, default=2, help="Nombre de filings traités en parallèle (1 à 4 ; défaut : 2)")
    parser.add_argument("--groq-min-interval", type=float, default=1.05, help="Intervalle minimal entre appels Groq (secondes)")

    parser.add_argument(
        "--all",
        action="store_true",
        help="Explicitly opt in to processing all selected filings",
    )
    parser.add_argument("--no-ocr", action="store_true", help="Diagnostic run only")
    parser.add_argument(
        "--vision-model",
        default=None,
        help="Vision model: Ollama (e.g. qwen2.5vl:3b) or Groq (groq:qwen/qwen3.8-27b)",
    )
    parser.add_argument("--taxonomy-package", action="append", default=[])
    parser.add_argument("--require-xbrl-validation", action="store_true")
    parser.add_argument("--retry-review", action="store_true")
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Faster bulk mode: selective VLM filtering and no artifact read-back; source SHA-256 checks remain enabled",
    )
    parser.add_argument(
        "--verify-artifacts",
        action="store_true",
        help="Also read back and verify every processed MinIO artifact (overrides --fast for this check)",
    )
    parser.add_argument(
        "--vision-mode",
        choices=("all", "selective", "off"),
        default=None,
        help="all=analyze every image; selective=skip only obvious decorative assets; off=OCR only",
    )
    parser.add_argument("--image-cache-dir", default=".cache/fingraph/image-analysis")
    parser.add_argument("--no-image-cache", action="store_true")

    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive")
    if not 1 <= args.workers <= 4:
        parser.error("--workers must be between 1 and 4")
    if args.groq_min_interval < 0:
        parser.error("--groq-min-interval cannot be negative")
    if args.pending_only and args.retry_review:
        parser.error("--pending-only and --retry-review are mutually exclusive")
    if not (args.all or args.ticker or args.accession or args.limit):
        parser.error("Select --accession, --ticker, --limit or --all")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    raise SystemExit(asyncio.run(run(args), loop_factory=asyncio.SelectorEventLoop))


if __name__ == "__main__":
    main()
