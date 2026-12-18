import hashlib
import tempfile
import unittest
from pathlib import Path

import httpx

from app.ingestion.sec.filing_download import (
    FileValidationError, StreamingSecClient, validate_file,
)

URL = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/report.htm"


class DownloadTests(unittest.TestCase):
    def client(self, handler):
        clock = [0.0]
        def sleep(seconds):
            clock[0] += seconds
        return StreamingSecClient(
            "FinGraph test test@example.com",
            transport=httpx.MockTransport(handler),
            clock=lambda: clock[0],
            sleep=sleep,
        )

    def test_hash_and_stream(self):
        content = b"<html><body>Report</body></html>"
        with tempfile.TemporaryDirectory() as tmp, self.client(
            lambda request: httpx.Response(200, content=content)
        ) as client:
            path = Path(tmp) / "file"
            sha, size = client.stream_to(URL, path)
            self.assertEqual(size, len(content))
            self.assertEqual(sha, hashlib.sha256(content).hexdigest())
            self.assertEqual(validate_file(path, "report.htm"), "text/html")

    def test_size_limit_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp, self.client(
            lambda request: httpx.Response(200, content=b"a" * 100)
        ) as client:
            path = Path(tmp) / "file"
            with self.assertRaises(FileValidationError):
                client.stream_to(URL, path, max_bytes=10)
            self.assertFalse(path.exists())
            self.assertFalse(path.with_name("file.part").exists())

    def test_retry_on_server_error(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, content=b"ok")
        with tempfile.TemporaryDirectory() as tmp, self.client(handler) as client:
            path = Path(tmp) / "file"
            client.stream_to(URL, path)
            self.assertEqual(path.read_bytes(), b"ok")
            self.assertEqual(len(calls), 2)

    def test_partial_stream_restart(self):
        calls = []
        class Interrupted(httpx.SyncByteStream):
            def __iter__(self):
                yield b"a" * 70000
                raise httpx.ReadError("interrupted")
        def handler(request):
            calls.append(request)
            return (httpx.Response(200, stream=Interrupted()) if len(calls) == 1
                    else httpx.Response(200, content=b"complete"))
        with tempfile.TemporaryDirectory() as tmp, self.client(handler) as client:
            path = Path(tmp) / "file"
            client.stream_to(URL, path)
            self.assertEqual(path.read_bytes(), b"complete")
            self.assertFalse(path.with_name("file.part").exists())

    def test_block_page_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "file"
            path.write_bytes(b"<html><title>Access Denied</title></html>")
            with self.assertRaises(FileValidationError):
                validate_file(path, "report.htm")

    def test_xml_requires_xbrl_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "file"
            path.write_bytes(b"<xbrl xmlns='http://www.xbrl.org/2003/instance'/>")
            self.assertEqual(validate_file(path, "report_htm.xml"), "application/xml")
            path.write_bytes(b"<!DOCTYPE xbrl [<!ENTITY x SYSTEM 'file:///etc/passwd'>]><xbrl>&x;</xbrl>")
            with self.assertRaises(FileValidationError):
                validate_file(path, "report_htm.xml")

    def test_explicit_retry_after(self):
        calls = []
        def handler(request):
            calls.append(request)
            return (httpx.Response(429, headers={"Retry-After": "120"}) if len(calls) == 1
                    else httpx.Response(200, content=b"ok"))
        with tempfile.TemporaryDirectory() as tmp, self.client(handler) as client:
            with self.assertRaises(httpx.HTTPStatusError):
                client.stream_to(URL, Path(tmp) / "file")
        self.assertEqual(len(calls), 1)

    def test_redirect_is_not_followed(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})
        with tempfile.TemporaryDirectory() as tmp, self.client(handler) as client:
            with self.assertRaises(httpx.HTTPStatusError):
                client.stream_to(URL, Path(tmp) / "file")
        self.assertEqual(len(calls), 1)
