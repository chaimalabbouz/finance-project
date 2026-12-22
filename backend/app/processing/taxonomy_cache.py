"""Inventory SEC taxonomy dependencies and prepare Arelle's local cache.

Scan only XML already registered by the acquisition pipeline. Never send a
company filing to Arelle in online mode. Only approved publisher entrypoints
can be loaded online. Legacy HTTP references are checked offline only.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, urlunsplit, unquote

from .xbrl_parser import XL, XSI, xml_tree

# Exact hosts (not suffix matching).
PUBLISHERS = frozenset({
    "xbrl.fasb.org", "xbrl.sec.gov",
    "www.xbrl.org", "xbrl.org",
    "www.w3.org", "w3.org", "xbrl.ifrs.org",
})


def normalize_reference(value: str) -> tuple[str, bool] | None:
    """Return a remote XML dependency and whether its entrypoint is approved."""
    value = value.strip()
    if not value:
        return None
    try:
        u = urlsplit(value)
        if not u.scheme and not u.netloc:
            return None  # local filing reference
        if not unquote(u.path).lower().endswith((".xml", ".xsd")):
            return None
        path = unquote(u.path)
        allowed = (
            u.scheme in {"https", "http"}
            and u.hostname in PUBLISHERS
            and u.netloc == u.hostname  # no credentials, port, or host alias
            and not u.query
            and path == u.path  # no encoded URLs
            and path.startswith("/")
            and not any(p in {"..", "."} for p in path.split("/"))
            and "\\" not in path
            and not any(ord(c) < 32 or c.isspace() for c in value)
        )
        return urlunsplit((u.scheme, u.netloc, u.path, u.query, "")), bool(allowed)
    except ValueError:
        return value, False


def references(path: Path) -> tuple[set[str], set[str]]:
    approved, blocked = set(), set()
    root = xml_tree(path).getroot()
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        if node.get("{http://www.w3.org/XML/1998/namespace}base"):
            raise ValueError("xml:base requires manual review")
        values = [
            node.get("schemaLocation"),
            node.get(f"{{{XL}}}href"),
            node.get(f"{{{XSI}}}noNamespaceSchemaLocation"),
        ]
        pairs = node.get(f"{{{XSI}}}schemaLocation", "").split()
        if len(pairs) % 2:
            raise ValueError("Malformed xsi:schemaLocation")
        values.extend(pairs[1::2])
        for value in filter(None, values):
            result = normalize_reference(value)
            if result:
                url, allowed = result
                (approved if allowed else blocked).add(url)
    return approved, blocked


def load_taxonomy(url: str, *, online: bool, user_agent: str) -> tuple[bool, str]:
    from arelle.api.Session import Session
    from arelle.RuntimeOptions import RuntimeOptions

    normalized = normalize_reference(url)
    if normalized != (url, True):
        return False, "Unapproved entrypoint"
    if online and urlsplit(url).scheme != "https":
        return False, "Legacy HTTP entrypoint must be available offline"
    try:
        opts = RuntimeOptions(
            entrypointFile=url,
            internetConnectivity="online" if online else "offline",
            internetRecheck="never",
            httpUserAgent=user_agent,
            validate=False,
            keepOpen=True,
            logFile="logToBuffer",
        )
        with Session() as session:
            session.run(opts)
            models = session.get_models()
            good = bool(models) and all(
                m.modelDocument is not None and not m.errors for m in models
            )
            return good, "" if good else session.get_logs("xml")[-4000:]
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"[:4000]


def prepare_urls(urls: list[str], user_agent: str, loader=load_taxonomy) -> list[dict]:
    results = []
    # Secure entrypoints first; legacy standard schemas may then be cached.
    for url in sorted(set(urls), key=lambda u: (not u.startswith("https://"), u)):
        ok, reason = loader(url, online=False, user_agent=user_agent)
        action = "reused"
        if not ok and url.startswith("https://"):
            ok, reason = loader(url, online=True, user_agent=user_agent)
            action = "prepared"
            if ok:  # Prove that the next offline session can use the cache.
                ok, reason = loader(url, online=False, user_agent=user_agent)
        result = {"url": url, "status": action if ok else "failed"}
        if not ok:
            result["reason"] = reason
        results.append(result)
        print(f"{result['status']}: {url}", flush=True)
    return results


async def inventory() -> dict:
    from sqlalchemy import select, text
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.db.session import engine
    from app.models.document import Document
    from app.models.filing import Filing
    from app.ingestion.sec.filing_index import POLICY_VERSION
    from app.storage.object_storage import get_storage

    Session = async_sessionmaker(engine, expire_on_commit=False)
    approved, blocked = defaultdict(set), defaultdict(set)
    errors = []
    checked = 0
    try:
        # Same global advisory lock as acquisition and document processing.
        async with engine.connect() as lock:
            got = (await lock.execute(text("SELECT pg_try_advisory_lock(82390431)"))).scalar_one()
            await lock.commit()
            if not got:
                raise RuntimeError("Acquisition or processing is already running")
            try:
                async with Session() as session:
                    filings = (await session.scalars(select(Filing.id).where(
                        Filing.raw_metadata["discovery_version"].astext == "sec-discovery-v1"
                    ))).all()
                    rows = (await session.execute(select(
                        Document.storage_key, Document.sha256, Document.original_filename,
                        Document.status, Filing.accession_number
                    ).join(Filing, Filing.id == Document.filing_id)
                    .where(
                        Filing.raw_metadata["discovery_version"].astext == "sec-discovery-v1",
                        Document.source_type == "sec_edgar", Document.corpus_type == "public",
                        Document.document_metadata["policy_version"].astext == POLICY_VERSION,
                        Document.document_metadata["role"].astext == "xbrl",
                    ))).all()
                if not filings or not rows:
                    raise RuntimeError("No registered XBRL corpus found")
                storage = get_storage()
                print(f"Scanning {len(rows)} XBRL files for {len(filings)} filings...", flush=True)
                with TemporaryDirectory(prefix="fingraph-taxonomies-") as temp:
                    path = Path(temp) / "source.xml"
                    for key, sha, filename, status, accession in rows:
                        try:
                            if status != "downloaded" or not key or not sha:
                                raise ValueError("Document not downloaded")
                            if not filename or Path(filename).suffix.lower() not in {".xml", ".xsd"}:
                                raise ValueError("Unexpected file type")
                            storage.download_file(key, path)
                            with path.open("rb") as f:
                                if hashlib.file_digest(f, "sha256").hexdigest() != sha:
                                    raise ValueError("SHA-256 mismatch")
                            a, b = references(path)
                            for url in a:
                                approved[url].add(accession)
                            for url in b:
                                blocked[url].add(accession)
                            checked += 1
                        except Exception as exc:
                            errors.append({"accession": accession, "file": filename,
                                           "reason": f"{type(exc).__name__}: {exc}"[:500]})
                        finally:
                            path.unlink(missing_ok=True)
                        if (checked + len(errors)) % 100 == 0:
                            print(f"Scanned {checked + len(errors)}/{len(rows)}", flush=True)
            finally:
                await lock.execute(text("SELECT pg_advisory_unlock(82390431)"))
                await lock.commit()
    finally:
        await engine.dispose()

    return {
        "filings": len(filings), "xbrl_files": len(rows), "checked": checked,
        "approved": {k: sorted(v) for k, v in sorted(approved.items())},
        "blocked": {k: sorted(v) for k, v in sorted(blocked.items())},
        "scan_errors": errors,
    }


def main() -> int:
    from dotenv import load_dotenv

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prepare", action="store_true", help="Load approved official entrypoints")
    p.add_argument("--report", type=Path, default=Path("taxonomy-preparation-report.json"))
    args = p.parse_args()
    load_dotenv(dotenv_path=".env")
    ua = os.getenv("SEC_USER_AGENT")
    if args.prepare and not ua:
        p.error("SEC_USER_AGENT must be configured")
    report = asyncio.run(inventory(), loop_factory=asyncio.SelectorEventLoop)
    print(f"Unique approved URLs: {len(report['approved'])}")
    print(f"Blocked URLs: {len(report['blocked'])}")
    print(f"Scan errors: {len(report['scan_errors'])}")
    for url in report["blocked"]:
        print(f"Blocked: {url}")
    for error in report["scan_errors"][:20]:
        print(f"Scan error: {error}")
    report["created_at"] = datetime.now(timezone.utc).isoformat()
    report["results"] = []
    report["mode"] = "prepare" if args.prepare else "scan"
    # Save inventory even if interrupted while preparing.
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.prepare and not report["scan_errors"] and not report["blocked"]:
        report["results"] = prepare_urls(list(report["approved"]), ua)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    failed = sum(r["status"] == "failed" for r in report["results"])
    print(f"Failed taxonomies: {failed}")
    print(f"Report: {args.report}")
    if report["blocked"] or report["scan_errors"] or failed:
        return 2
    if args.prepare and len(report["results"]) != len(report["approved"]):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
