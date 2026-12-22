"""Opt-in real check: migration, MinIO contents and idempotence, one Apple filing.
Runs diagnostic processing without OCR/VLM by design. Does not contact SEC.
"""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

@unittest.skipUnless(os.getenv("RUN_PROCESSING_LIVE")=="1","Set RUN_PROCESSING_LIVE=1 for PostgreSQL/MinIO integration")
class LiveProcessingTests(unittest.TestCase):
    def test_apple_processing_and_reuse(self):
        accession=os.getenv("PROCESSING_TEST_ACCESSION","0000320193-25-000079")
        command=[sys.executable,"-m","app.processing.cli","--accession",accession,"--no-ocr"]
        first=subprocess.run(command,capture_output=True,text=True,timeout=900)
        self.assertIn(first.returncode,(0,2),first.stdout+first.stderr)
        second=subprocess.run(command,capture_output=True,text=True,timeout=900)
        self.assertIn(second.returncode,(0,2),second.stdout+second.stderr)
        self.assertIn("reused processing result",second.stderr)
        async def check():
            from sqlalchemy import select
            from sqlalchemy.ext.asyncio import async_sessionmaker
            from app.db.session import engine
            from app.models.filing import Filing
            from app.models.processing import processing_runs,processed_documents,financial_facts
            from app.storage.object_storage import get_storage
            try:
                async with async_sessionmaker(engine)() as session:
                    q=(select(processing_runs).join(Filing,processing_runs.c.filing_id==Filing.id)
                       .where(Filing.accession_number==accession).order_by(processing_runs.c.started_at.desc()))
                    runs=(await session.execute(q)).mappings().all()
                    run=next(x for x in runs if x["status"] in ("complete","review_required") and x["details"]["settings"]["ocr"] is False)
                    docs=(await session.execute(select(processed_documents).where(processed_documents.c.run_id==run["id"]))).mappings().all()
                    facts=(await session.execute(select(financial_facts.c.fact_key).where(financial_facts.c.run_id==run["id"]).limit(1))).all()
                    self.assertTrue(docs);self.assertTrue(facts)
                with TemporaryDirectory() as tmp:
                    path=Path(tmp)/"processed.json"
                    get_storage().download_file(docs[0]["storage_key"],path)
                    self.assertTrue(json.loads(path.read_text(encoding="utf-8"))["blocks"])
            finally:
                await engine.dispose()
        asyncio.run(check(),loop_factory=asyncio.SelectorEventLoop)
