"""Commands for steps 2.3, 2.4 and 2.5; run each stage and validate independently."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx
from minio.error import S3Error
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.session import engine
from app.ingestion.sec.filing_discovery import (
    FISCAL_YEARS, checked_accession, checked_filename, archive_base,
    fetch_history, select_filings,
)
from app.ingestion.sec.filing_download import get_streaming_client, sha256_file, validate_file
from app.ingestion.sec.filing_index import (
    FileEntry, fetch_index, manifest_bytes, referenced_images, POLICY_VERSION,
)
from app.ingestion.sec.universe import TARGET_TICKERS
from app.models.document import Document
from app.models.filing import Filing
from app.repositories.filing_repository import FilingRepository, prefix
from app.storage.object_storage import get_storage

LOG = logging.getLogger(__name__)
Session = async_sessionmaker(engine, expire_on_commit=False)


def upload_bytes(storage, key: str, content: bytes, mime: str) -> None:
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "payload"
        path.write_bytes(content)
        storage.upload_file(path, key, mime)
        stat = storage.client.stat_object(bucket_name=storage.bucket, object_name=key)
        if stat.size != len(content):
            raise IOError(f"Incomplete archived object: {key}")


def read_object(storage, key: str) -> bytes:
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "payload"
        storage.download_file(key, path)
        return path.read_bytes()


def archive_manifest(storage, cik, accession, source_url, raw, entries) -> tuple[str, str]:
    root = prefix(cik, accession)
    index_hash = hashlib.sha256(raw).hexdigest()
    index_key = f"{root}/inventory/{index_hash}.html"
    upload_bytes(storage, index_key, raw, "text/html")
    manifest = manifest_bytes(cik, accession, source_url, entries)
    manifest_key = f"{root}/manifests/{hashlib.sha256(manifest).hexdigest()}.json"
    upload_bytes(storage, manifest_key, manifest, "application/json")
    return index_key, manifest_key


async def start_job(kind, *, company_id=None, filing_id=None) -> UUID:
    async with Session() as session:
        return await FilingRepository(session).start_job(kind, company_id=company_id, filing_id=filing_id)


async def finish_job(job_id, total, succeeded, failed, error=None):
    async with Session() as session:
        await FilingRepository(session).finish_job(
            job_id, total=total, succeeded=succeeded, failed=failed, error=error,
        )


def must_stop(exc: Exception) -> bool:
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {403, 429}


async def discover(args, client, storage) -> int:
    async with Session.begin() as session:
        registrants = await FilingRepository(session).registrants(args.ticker)
    coverage: dict[tuple[str, int], dict[str, set]] = {}
    errors = 0
    for registrant in registrants:
        job = await start_job("sec_filing_discovery", company_id=registrant.company_id)
        try:
            records, snapshots, metadata = await asyncio.to_thread(fetch_history, client, registrant.cik, FISCAL_YEARS)
            for snapshot in snapshots:
                await asyncio.to_thread(upload_bytes, storage, snapshot.key, snapshot.content, "application/json")
            selected = select_filings(records, FISCAL_YEARS,
                                      include_8k=not args.core_only, include_proxy=args.include_proxy)
            async with Session.begin() as session:
                repo = FilingRepository(session)
                await repo.update_company(registrant, metadata)
                await repo.upsert_filings(registrant, selected, [snap.key for snap in snapshots])
            for row in selected:
                if row.form in {"10-K", "10-Q"}:
                    slot = coverage.setdefault((registrant.ticker, row.fiscal_year), {"10-K": set(), "10-Q": set()})
                    slot[row.form].add(row.report_date)
            await finish_job(job, len(selected), len(selected), 0)
            LOG.info("%s CIK %s: %d selected filings, %d source snapshots", registrant.ticker, registrant.cik, len(selected), len(snapshots))
        except Exception as exc:
            errors += 1
            await finish_job(job, 1, 0, 1, type(exc).__name__ + ": " + str(exc))
            LOG.error("Discovery failed for %s: %s", registrant.cik, exc)
            if must_stop(exc):
                raise
    for ticker in (args.ticker,) if args.ticker else TARGET_TICKERS:
        for year in FISCAL_YEARS:
            counts = coverage.get((ticker, year), {"10-K": set(), "10-Q": set()})
            k, q = len(counts["10-K"]), len(counts["10-Q"])
            LOG.info("Coverage %s FY%d: %d 10-K, %d 10-Q", ticker, year, k, q)
            if (k, q) != (1, 3):
                errors += 1
                LOG.warning("Coverage requires review: %s FY%d", ticker, year)
    return errors


async def targets(args):
    async with Session() as session:
        rows = await FilingRepository(session).list_filings(args.ticker, args.accession, args.limit)
        return [(f.id, f.company_id, cik, f.accession_number, f.primary_document) for f, cik in rows]


async def inventory(args, client, storage) -> int:
    rows = await targets(args)
    if not rows:
        raise ValueError("No matching filings; run discover first.")
    errors = 0
    for filing_id, company_id, cik, accession, primary in rows:
        job = await start_job("sec_filing_index", company_id=company_id, filing_id=filing_id)
        try:
            async with Session() as session:
                filing = await session.get(Filing, filing_id)
                prior = (filing.raw_metadata or {}).get("inventory_manifest_key")
                if prior and not args.refresh:
                    # A committed manifest and document registry already exist.
                    try:
                        await asyncio.to_thread(storage.client.stat_object, bucket_name=storage.bucket, object_name=prior)
                        await finish_job(job, 1, 1, 0)
                        LOG.info("Index already registered: %s", accession)
                        continue
                    except S3Error as exc:
                        if exc.code not in {"NoSuchKey", "NoSuchObject"}:
                            raise
            url, raw, entries = await asyncio.to_thread(fetch_index, client, cik, accession, primary)
            index_key, manifest_key = await asyncio.to_thread(archive_manifest, storage, cik, accession, url, raw, entries)
            async with Session.begin() as session:
                repo = FilingRepository(session)
                filing = await session.get(Filing, filing_id)
                await repo.register_entries(filing, cik, entries)
                filing.raw_metadata = {**(filing.raw_metadata or {}),
                                       "inventory_manifest_key": manifest_key, "inventory_html_key": index_key,
                                       "inventory_policy": POLICY_VERSION}
            count = sum(e.selected for e in entries)
            await finish_job(job, len(entries), len(entries), 0)
            LOG.info("%s: %d files inventoried; %d selected", accession, len(entries), count)
        except Exception as exc:
            errors += 1
            await finish_job(job, 1, 0, 1, type(exc).__name__ + ": " + str(exc))
            LOG.error("Index failed %s: %s", accession, exc)
            if must_stop(exc):
                raise
    return errors


def fetch_document(client, storage, doc: dict, cik: str, accession: str) -> tuple[str, int, str, list[str], bool]:
    """Fetch one selected file, or verify and reuse a prior valid object."""
    name = checked_filename(doc["filename"])
    role = doc["role"]
    if role not in {"primary", "exhibits", "xbrl", "images"}:
        raise ValueError("Invalid document role.")
    if doc["url"] != archive_base(cik, accession) + name:
        raise ValueError("Document URL differs from its filing directory.")
    if doc["key"] != f"{prefix(cik, accession)}/{role}/{name}":
        raise ValueError("Document key differs from its filing identity.")
    is_html = Path(name).suffix.lower() in {".html", ".htm", ".xhtml"}
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "download"
        verified = False
        if doc["status"] in {"downloaded", "processing", "indexed"} and doc["sha256"] and doc["size"]:
            try:
                stat = storage.client.stat_object(bucket_name=storage.bucket, object_name=doc["key"])
                if stat.size == doc["size"]:
                    # Read only if HTML needs inspecting; otherwise check stored size.
                    if is_html:
                        storage.download_file(doc["key"], path)
                        verified = sha256_file(path) == doc["sha256"]
                    else:
                        verified = True
            except S3Error as exc:
                if exc.code not in {"NoSuchKey", "NoSuchObject"}:
                    raise
        if verified:
            refs = referenced_images(path.read_bytes(), cik, accession) if is_html else []
            return doc["sha256"], doc["size"], doc["mime"], refs, True
        sha, size = client.stream_to(doc["url"], path)
        mime = validate_file(path, name)
        announced = doc.get("announced_size")
        if announced is not None and announced != size:
            LOG.warning("SEC announced %s bytes, received %s for %s", announced, size, name)
        if doc["sha256"] and doc["status"] in {"downloaded", "processing", "indexed"} and sha != doc["sha256"]:
            raise ValueError("Existing validated file changed; investigate rather than overwrite original.")
        refs = referenced_images(path.read_bytes(), cik, accession) if is_html else []
        storage.upload_file(path, doc["key"], mime)
        # Full read-back verifies the original stored bytes before changing SQL status.
        check = Path(tmp) / "readback"
        storage.download_file(doc["key"], check)
        if check.stat().st_size != size or sha256_file(check) != sha:
            raise IOError("MinIO read-back integrity check failed.")
        return sha, size, mime, refs, False


async def download_one(client, storage, document_id, cik, accession) -> tuple[list[str], bool]:
    async with Session() as session:
        doc = await session.get(Document, document_id)
        meta = dict(doc.document_metadata or {})
        values = dict(filename=doc.original_filename, role=meta.get("role"), url=doc.source_url,
                      key=doc.storage_key, status=doc.status, sha256=doc.sha256,
                      size=doc.file_size_bytes, mime=doc.mime_type, announced_size=meta.get("announced_size"))
    try:
        sha, size, mime, refs, reused = await asyncio.to_thread(fetch_document, client, storage, values, cik, accession)
    except Exception as exc:
        async with Session.begin() as session:
            current = await session.get(Document, document_id)
            # Preserve previously validated state on a recovery error; expose error in metadata/job.
            if current.status not in {"downloaded", "processing", "indexed"}:
                current.status = "failed"
            current.document_metadata = {**(current.document_metadata or {}),
                                         "last_download_error": type(exc).__name__ + ": " + str(exc)[:1000]}
        raise
    async with Session.begin() as session:
        current = await session.get(Document, document_id)
        duplicates = (await session.scalars(select(Document.id).where(
            Document.sha256 == sha, Document.id != current.id,
            Document.corpus_type == "public", Document.source_type == "sec_edgar",
        ).limit(1))).first()
        current.sha256, current.file_size_bytes, current.mime_type = sha, size, mime
        if current.status not in {"processing", "indexed"}:
            current.status = "downloaded"
        metadata = dict(current.document_metadata or {})
        metadata.pop("last_download_error", None)
        current.document_metadata = {**metadata, "integrity": "sha256",
                                      "duplicate_of_document_id": str(duplicates) if duplicates else None,
                                      "image_references": refs}
    return refs, reused


async def download(args, client, storage) -> int:
    rows = await targets(args)
    if not rows:
        raise ValueError("No matching filings; run discover and inventory first.")
    failures = 0
    for filing_id, company_id, cik, accession, _ in rows:
        job = await start_job("sec_download", company_id=company_id, filing_id=filing_id)
        succeeded = failed = 0
        total = 0
        try:
            async with Session() as session:
                filing = await session.get(Filing, filing_id)
                manifest_key = (filing.raw_metadata or {}).get("inventory_manifest_key")
                if not manifest_key:
                    raise ValueError("Missing inventory manifest; run inventory first.")
                docs = await FilingRepository(session).documents(filing_id)
                ids = [(d.id, d.original_filename, (d.document_metadata or {}).get("role")) for d in docs
                       if (d.document_metadata or {}).get("policy_version") == POLICY_VERSION]
            if not any(role == "primary" for _, _, role in ids):
                raise ValueError("No primary document registered.")
            manifest = json.loads(await asyncio.to_thread(read_object, storage, manifest_key))
            if manifest["cik"] != cik or manifest["accession"] != accession:
                raise ValueError("Inventory manifest identity mismatch.")
            entries = {entry["filename"]: FileEntry(**entry) for entry in manifest["files"]}
            selected_names = {entry.filename for entry in entries.values() if entry.selected}
            ids = [item for item in ids if item[1] in selected_names or item[2] == "images"]
            total = len(ids)
            referenced = set()
            error_messages = []
            for identifier, name, role in ids:
                if role == "images":
                    continue
                try:
                    refs, reused = await download_one(client, storage, identifier, cik, accession)
                    referenced.update(refs)
                    succeeded += 1
                    LOG.info("%s %s: %s", accession, name, "reused" if reused else "downloaded")
                except Exception as exc:
                    failed += 1
                    error_messages.append(f"{name}: {type(exc).__name__}: {exc}")
                    LOG.error("%s", error_messages[-1])
                    if must_stop(exc):
                        raise
            # Select referenced raster images listed in the SEC official manifest.
            image_entries = [
                replace(entries[name], selected=True, reason="referenced by a selected HTML document")
                for name in sorted(referenced)
                if name in entries and entries[name].role == "images"
            ]
            unlisted = sorted(referenced - set(entries))
            if unlisted:
                LOG.warning("%s: image references not listed in SEC index (not fetched): %s", accession, unlisted)
            async with Session.begin() as session:
                filing = await session.get(Filing, filing_id)
                repo = FilingRepository(session)
                await repo.register_entries(filing, cik, image_entries)
                selected_image_names = {e.filename for e in image_entries}
                images = [(d.id, d.original_filename) for d in await repo.documents(filing_id)
                          if (d.document_metadata or {}).get("role") == "images"
                          and d.original_filename in selected_image_names]
            total = sum(role != "images" for _, _, role in ids) + len(images)
            for identifier, name in images:
                try:
                    _, reused = await download_one(client, storage, identifier, cik, accession)
                    succeeded += 1
                    LOG.info("%s image %s: %s", accession, name, "reused" if reused else "downloaded")
                except Exception as exc:
                    failed += 1
                    error_messages.append(f"{name}: {type(exc).__name__}: {exc}")
                    LOG.error("%s", error_messages[-1])
                    if must_stop(exc):
                        raise
            report = json.dumps({"accession": accession, "manifest_key": manifest_key,
                                 "selected_images": [e.filename for e in image_entries],
                                 "unlisted_images": unlisted, "succeeded": succeeded, "failed": failed,
                                 "errors": error_messages}, sort_keys=True, indent=2).encode()
            report_key = f"{prefix(cik, accession)}/download-reports/{hashlib.sha256(report).hexdigest()}.json"
            await asyncio.to_thread(upload_bytes, storage, report_key, report, "application/json")
            async with Session.begin() as session:
                filing = await session.get(Filing, filing_id)
                filing.raw_metadata = {**(filing.raw_metadata or {}), "download_report_key": report_key}
            await finish_job(job, total, succeeded, failed, "; ".join(error_messages) or None)
            failures += failed
        except Exception as exc:
            failures += 1
            await finish_job(job, max(total, succeeded + failed, 1), succeeded, max(failed, 1),
                             type(exc).__name__ + ": " + str(exc))
            LOG.error("Download stage failed %s: %s", accession, exc)
            if must_stop(exc):
                raise
    return failures


async def run(args) -> int:
    # One acquisition process at a time in this local project. This is not a
    # distributed SEC rate-limiter; later Celery workers must share a Redis limiter.
    try:
        async with engine.connect() as lock:
            obtained = (await lock.execute(text("SELECT pg_try_advisory_lock(82390431)"))).scalar_one()
            await lock.commit()
            if not obtained:
                raise RuntimeError("Another acquisition process is running.")
            try:
                storage = get_storage()
                with get_streaming_client() as client:
                    stages = {"discover": discover, "inventory": inventory, "download": download}
                    return await stages[args.stage](args, client, storage)
            finally:
                await lock.execute(text("SELECT pg_advisory_unlock(82390431)"))
                await lock.commit()
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("discover", "inventory", "download"))
    parser.add_argument("--ticker", choices=TARGET_TICKERS)
    parser.add_argument("--accession", type=checked_accession)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--core-only", action="store_true", help="Discover only 10-K/Q and amendments")
    parser.add_argument("--include-proxy", action="store_true", help="Include DEF 14A in discovery")
    parser.add_argument("--refresh", action="store_true", help="Refresh filing indexes")
    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive.")
    if args.stage == "discover" and (args.accession or args.limit or args.refresh):
        parser.error("Discovery cannot be limited by accession or filing count.")
    if args.stage != "discover" and (args.core_only or args.include_proxy):
        parser.error("--core-only and --include-proxy apply only to discovery.")
    if args.stage != "inventory" and args.refresh:
        parser.error("--refresh applies only to inventory.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        errors = asyncio.run(run(args), loop_factory=asyncio.SelectorEventLoop)
    except Exception as exc:
        LOG.error("Acquisition stopped: %s: %s", type(exc).__name__, exc)
        sys.exit(1)
    if errors:
        LOG.error("Completed with %d failures or coverage warnings; review before proceeding.", errors)
        sys.exit(1)
    LOG.info("Stage %s completed successfully.", args.stage)


if __name__ == "__main__":
    main()
