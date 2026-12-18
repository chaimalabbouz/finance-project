from datetime import date
import unittest

import httpx

from app.ingestion.sec.filing_discovery import (
    DiscoveryError, FilingRecord, archive_base, checked_filename,
    fetch_history, select_filings,
)


def filing(n, form, period, filed, items=""):
    return FilingRecord(
        f"0000320193-25-{n:06d}", form, date.fromisoformat(filed),
        date.fromisoformat(period), "report.htm", None, items, {},
    )


def columns(records):
    return {
        "accessionNumber": [r.accession for r in records],
        "form": [r.form for r in records],
        "filingDate": [r.filing_date.isoformat() for r in records],
        "reportDate": [r.report_date.isoformat() for r in records],
        "primaryDocument": [r.primary_document for r in records],
        "items": [r.items for r in records],
    }


class FilingDiscoveryTests(unittest.TestCase):
    def test_fiscal_year_not_calendar_or_filing_year(self):
        records = [
            filing(1, "10-K", "2021-09-25", "2021-10-29"),
            filing(2, "10-Q", "2021-12-25", "2022-01-28"),
            filing(3, "10-Q", "2022-03-26", "2022-04-29"),
            filing(4, "10-Q", "2022-06-25", "2022-07-29"),
            filing(5, "10-K", "2022-09-24", "2022-10-28"),
            filing(6, "10-K/A", "2022-09-24", "2023-01-10"),
            filing(7, "8-K", "2022-01-10", "2022-01-10", "2.02,9.01"),
            filing(8, "8-K", "2022-01-10", "2022-01-10", "7.01"),
        ]
        result = select_filings(records, (2022,))
        self.assertEqual(len(result), 6)
        by_number = {r.accession: r for r in result}
        self.assertEqual(by_number[records[1].accession].fiscal_period, "Q1")
        self.assertEqual(by_number[records[1].accession].fiscal_year, 2022)
        self.assertEqual(by_number[records[5].accession].amends_accession, records[4].accession)
        self.assertNotIn(records[7].accession, by_number)
        self.assertEqual(len(select_filings(records, (2022,), include_8k=False)), 5)

    def test_historical_submissions_and_deduplication(self):
        row = filing(1, "10-K", "2022-09-24", "2022-10-28")
        calls = []
        class Client:
            def get(self, url):
                calls.append(url)
                if url.endswith("CIK0000320193.json"):
                    payload = {"cik": "0000320193", "filings": {
                        "recent": columns([row]),
                        "files": [{"name": "CIK0000320193-submissions-001.json", "filingTo": "2022-12-31"}],
                    }}
                else:
                    payload = columns([row])
                return httpx.Response(200, json=payload)
        rows, snapshots, _ = fetch_history(Client(), "0000320193", (2022,))
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(len(calls), 2)
        self.assertTrue(snapshots[0].key.startswith("raw/submissions/0000320193/"))

    def test_filing_directory_uses_registrant_not_accession_prefix(self):
        self.assertEqual(
            archive_base("0000320193", "0001193125-25-123456"),
            "https://www.sec.gov/Archives/edgar/data/320193/000119312525123456/",
        )

    def test_unsafe_filename(self):
        for name in ("../evil", "/etc/passwd", "..", "a/b.xml", "a\\b.xml"):
            with self.subTest(name=name), self.assertRaises(DiscoveryError):
                checked_filename(name)
