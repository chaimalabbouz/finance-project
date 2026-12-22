
"""Run versioned SEC document processing locally. One sequential filing at a time."""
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
from sqlalchemy import select,insert,update,delete,text
from sqlalchemy.ext.asyncio import async_sessionmaker
from app.db.session import engine
from app.models.document import Document
from app.models.processing import processing_runs,processed_documents,financial_tables,financial_table_rows,financial_facts,document_images
from app.repositories.filing_repository import FilingRepository
from app.ingestion.sec.filing_index import POLICY_VERSION
from app.storage.object_storage import get_storage
from .contracts import Source,VERSION
from .pipeline import process_filing,fingerprint
from .run_policy import should_skip_existing

LOG=logging.getLogger(__name__)
Session=async_sessionmaker(engine,expire_on_commit=False)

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
    seconds=max(0,int(seconds))
    hours,rem=divmod(seconds,3600)
    minutes,secs=divmod(rem,60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"

def log_progress(index,total,started,accession,status):
    elapsed=time.monotonic()-started
    average=elapsed/max(index,1)
    remaining=average*max(total-index,0)
    LOG.info("[%d/%d] %s: %s | elapsed=%s | ETA=%s",
             index,total,accession,status,duration(elapsed),duration(remaining))

async def save_result(run_id,filing_id,result):
    async with Session.begin() as session:
        for table in (document_images,financial_facts,financial_table_rows,financial_tables,processed_documents):
            await session.execute(delete(table).where(table.c.run_id==run_id))

        rows=[]
        for r in result["documents"]:
            rows.append({
                "run_id":run_id,
                "document_id":UUID(r["document_id"]),
                "storage_key":r["storage_key"],
                "blocks":r["blocks"]
            })
        if rows:
            await session.execute(insert(processed_documents),rows)

        table_records=[]
        for table in result["tables"]:
            table_records.append({
                "run_id":run_id,
                "table_id":table["table_id"],
                "document_id":UUID(table["document_id"]),
                "title":table["title"],
                "section":table["section"],
                "classification":table["classification"],
                "storage_key":table["storage_key"],
                "metadata":{k:v for k,v in table.items() if k!="rows"}
            })
        if table_records:
            await session.execute(insert(financial_tables),table_records)

        for table in result["tables"]:
            rows=[
                {
                    "run_id":run_id,
                    "table_id":table["table_id"],
                    "row_index":i,
                    "row_data":r
                }
                for i,r in enumerate(table["rows"])
            ]
            for i in range(0,len(rows),500):
                await session.execute(insert(financial_table_rows),rows[i:i+500])

        rows=[]
        for f in result["facts"]:
            rows.append({
                "run_id":run_id,
                "fact_key":f["fact_key"],
                "filing_id":filing_id,
                "document_id":UUID(f["source_document_id"]),
                "concept":f["concept"],
                "concept_name":f["concept_name"],
                "label":f.get("label"),
                "entity":f["entity"],
                "period_kind":f["period_kind"],
                "period_start":date_value(f["period_start"]),
                "period_end":date_value(f["period_end"]),
                "unit":f["unit"],
                "dimensions":f["dimensions"],
                "value_numeric":Decimal(f["value_numeric"]) if f["value_numeric"] is not None else None,
                "value_text":f["value_text"],
                "is_nil":f["is_nil"],
                "possible_conflict":f["possible_conflict"],
                "metadata":f
            })
        for i in range(0,len(rows),500):
            await session.execute(insert(financial_facts),rows[i:i+500])

        rows=[
            {
                "run_id":run_id,
                "image_id":r["image_id"],
                "document_id":UUID(r["document_id"]),
                "target_document_id":UUID(r["target_document_id"]),
                "section":r["section"],
                "image_type":r["image_type"],
                "relevant":r["relevant"],
                "sha256":r["sha256"],
                "storage_key":r["asset_key"],
                "metadata":r
            }
            for r in result["images"]
        ]
        for i in range(0,len(rows),500):
            await session.execute(insert(document_images),rows[i:i+500])

        await session.execute(
            update(processing_runs)
            .where(processing_runs.c.id==run_id)
            .values(
                status=result["report"]["completeness"],
                finished_at=now(),
                report_key=result["report_key"],
                details=result["report"]
            )
        )

async def process(args):
    # Same lock as acquisition so the source snapshot cannot be changed by another pipeline.
    async with engine.connect() as lock:
        got=(await lock.execute(
            text("SELECT pg_try_advisory_lock(82390431)")
        )).scalar_one()
        await lock.commit()

        if not got:
            raise RuntimeError("SEC acquisition or processing already running")

        try:
            storage=get_storage()

            async with Session() as session:
                selected=await FilingRepository(session).list_filings(
                    args.ticker,args.accession,args.limit
                )
                filing_ids=[(f.id,cik) for f,cik in selected]

            if not filing_ids:
                raise ValueError("No matching filings")

            packages=[str(Path(p).resolve()) for p in args.taxonomy_package]
            package_hashes={}

            for p in packages:
                path=Path(p)
                if not path.is_file():
                    raise ValueError(f"Taxonomy package missing: {path}")
                with path.open("rb") as f:
                    package_hashes[p]=hashlib.file_digest(f,"sha256").hexdigest()

            vision_mode=args.vision_mode or ("selective" if args.fast else "all")
            vision_model=None if vision_mode=="off" else args.vision_model
            cache_dir=None if args.no_image_cache else str(Path(args.image_cache_dir).resolve())

            options={
                "ocr":not args.no_ocr,
                "vision_model":vision_model,
                "vision_mode":vision_mode,
                "require_xbrl_validation":args.require_xbrl_validation,
                "taxonomy_packages":packages,
                "taxonomy_hashes":package_hashes,
                "image_cache_dir":cache_dir,
                "verify_artifacts":not args.fast or args.verify_artifacts,
                "dependencies":{
                    name:version(name)
                    for name in (
                        "lxml",
                        "pillow",
                        "pytesseract",
                        "arelle-release",
                        "httpx",
                        "groq"
                    )
                }
            }

            LOG.info(
                "Selected %d filings | OCR=%s | vision=%s | model=%s | artifact_readback=%s | image_cache=%s",
                len(filing_ids),
                options["ocr"],
                vision_mode,
                vision_model or "off",
                options["verify_artifacts"],
                cache_dir or "off"
            )

            failed=review=0
            batch_started=time.monotonic()
            total=len(filing_ids)

            for index,(filing_id,cik) in enumerate(filing_ids,1):
                run_id=job_id=None
                accession=str(filing_id)

                LOG.info("[%d/%d] Starting filing_id=%s",index,total,filing_id)

                try:
                    async with Session() as session:
                        from app.models.filing import Filing

                        filing=await session.get(Filing,filing_id)
                        docs=await FilingRepository(session).documents(filing_id)

                        docs=[
                            d for d in docs
                            if (d.document_metadata or {}).get("policy_version")==POLICY_VERSION
                        ]

                        if not docs or not any(
                            (d.document_metadata or {}).get("role")=="primary"
                            for d in docs
                        ):
                            raise ValueError("No selected primary document")

                        if any(
                            d.status not in {"downloaded","processing","indexed","processed"}
                            or not d.sha256
                            or not d.storage_key
                            for d in docs
                        ):
                            raise ValueError("Filing contains unacquired documents")

                        sources=[
                            Source(
                                document_id=str(d.id),
                                filing_id=str(filing_id),
                                accession=filing.accession_number,
                                cik=cik,
                                ticker=(filing.raw_metadata or {}).get("target_ticker"),
                                form_type=filing.form_type,
                                fiscal_year=filing.fiscal_year,
                                filename=d.original_filename,
                                url=d.source_url,
                                storage_key=d.storage_key,
                                sha256=d.sha256,
                                mime_type=d.mime_type,
                                role=d.document_metadata["role"]
                            )
                            for d in docs
                        ]

                        company_id=filing.company_id
                        accession=filing.accession_number

                    fp=fingerprint(sources,options)
                    run_id=uuid5(NAMESPACE_URL,VERSION+"/"+fp)

                    async with Session.begin() as session:
                        prior=(
                            await session.execute(
                                select(processing_runs).where(
                                    processing_runs.c.id==run_id
                                )
                            )
                        ).mappings().first()

                        if prior and should_skip_existing(
                            prior["status"],args.retry_review
                        ):
                            LOG.info(
                                "%s: reused processing result (%s)",
                                accession,prior["status"]
                            )
                            review+=prior["status"]=="review_required"
                            log_progress(
                                index,total,batch_started,accession,"reused"
                            )
                            continue

                        if prior:
                            await session.execute(
                                update(processing_runs)
                                .where(processing_runs.c.id==run_id)
                                .values(
                                    status="running",
                                    started_at=now(),
                                    finished_at=None,
                                    details={}
                                )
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
                                    details={}
                                )
                            )

                    async with Session() as session:
                        job_id=await FilingRepository(session).start_job(
                            "sec_document_processing",
                            company_id=company_id,
                            filing_id=filing_id,
                            total=len(sources)
                        )

                    result=await asyncio.to_thread(
                        process_filing,sources,storage,options
                    )

                    await save_result(run_id,filing_id,result)

                    count=len(sources)
                    is_review=result["report"]["completeness"]!="complete"

                    async with Session() as session:
                        await FilingRepository(session).finish_job(
                            job_id,
                            total=count,
                            succeeded=count,
                            failed=0,
                            error=None
                        )

                    review+=is_review

                    LOG.info(
                        "%s: %s, documents=%s tables=%s images=%s facts=%s",
                        accession,
                        result["report"]["completeness"],
                        len(result["documents"]),
                        len(result["tables"]),
                        len(result["images"]),
                        len(result["facts"])
                    )

                    log_progress(
                        index,total,batch_started,accession,
                        result["report"]["completeness"]
                    )

                except Exception as exc:
                    failed+=1
                    LOG.error(
                        "%s: %s: %s",
                        filing_id,type(exc).__name__,exc
                    )

                    if run_id:
                        async with Session.begin() as session:
                            await session.execute(
                                update(processing_runs)
                                .where(processing_runs.c.id==run_id)
                                .values(
                                    status="failed",
                                    finished_at=now(),
                                    details={
                                        "error":type(exc).__name__+": "+str(exc)[:1000]
                                    }
                                )
                            )

                    if job_id:
                        async with Session() as session:
                            await FilingRepository(session).finish_job(
                                job_id,
                                total=1,
                                succeeded=0,
                                failed=1,
                                error=str(exc)
                            )

                    log_progress(
                        index,total,batch_started,accession,"failed"
                    )

            LOG.info(
                "Result: failures=%d, review_required=%d",
                failed,review
            )
            return 1 if failed else 2 if review else 0

        finally:
            await lock.execute(
                text("SELECT pg_advisory_unlock(82390431)")
            )
            await lock.commit()

async def run(args):
    try:
        return await process(args)
    finally:
        await engine.dispose()

def main():
    p=argparse.ArgumentParser(description=__doc__)

    p.add_argument("--ticker")
    p.add_argument("--accession")
    p.add_argument("--limit",type=int)

    p.add_argument(
        "--all",
        action="store_true",
        help="Explicitly opt in to processing all selected filings"
    )

    p.add_argument(
        "--no-ocr",
        action="store_true",
        help="Diagnostic run only"
    )

    p.add_argument(
        "--vision-model",
        default=None,
        help="Vision model: Ollama (e.g. qwen2.5vl:3b) or Groq "
             "(groq:qwen/qwen3.8-27b; requires Groq support in images.py)"
    )

    p.add_argument("--taxonomy-package",action="append",default=[])

    p.add_argument("--require-xbrl-validation",action="store_true")
    p.add_argument("--retry-review",action="store_true")

    p.add_argument(
        "--fast",
        action="store_true",
        help="Faster bulk mode: selective VLM filtering and no artifact read-back; source SHA-256 checks remain enabled"
    )

    p.add_argument(
        "--verify-artifacts",
        action="store_true",
        help="Also read back and verify every processed MinIO artifact (overrides --fast for this check)"
    )

    p.add_argument(
        "--vision-mode",
        choices=("all","selective","off"),
        default=None,
        help="all=analyze every image; selective=skip only obvious decorative assets; off=OCR only"
    )

    p.add_argument(
        "--image-cache-dir",
        default=".cache/fingraph/image-analysis"
    )

    p.add_argument("--no-image-cache",action="store_true")

    args=p.parse_args()

    if args.limit is not None and args.limit<=0:
        p.error("--limit must be positive")

    if not (args.all or args.ticker or args.accession or args.limit):
        p.error("Select --accession, --ticker, --limit or --all")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s"
    )

    raise SystemExit(
        asyncio.run(run(args),loop_factory=asyncio.SelectorEventLoop)
    )

if __name__=="__main__":
    main()
