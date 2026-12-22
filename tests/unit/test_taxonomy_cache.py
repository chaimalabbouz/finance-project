from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.processing.taxonomy_cache import normalize_reference, references, prepare_urls

GOOD = "https://xbrl.fasb.org/us-gaap/2025/elts/us-gaap-2025.xsd"


class TaxonomyCacheTests(unittest.TestCase):
    def test_fragment_dedup(self):
        self.assertEqual(normalize_reference(GOOD + "#Revenue"), (GOOD, True))

    def test_local_not_remote(self):
        self.assertIsNone(normalize_reference("aapl-20250927.xsd#Revenue"))

    def test_block_untrusted(self):
        for url in (
            "https://xbrl.fasb.org.evil.com/x.xsd",
            "https://127.0.0.1/x.xsd",
            "https://user@xbrl.fasb.org/x.xsd",
            "https://xbrl.fasb.org:443/x.xsd",
            "https://xbrl.fasb.org/../x.xsd",
            "https://xbrl.fasb.org/%2e%2e/x.xsd",
            "https://xbrl.fasb.org/x.xsd?q=1",
            "file:///etc/x.xsd",
            "//evil.com/x.xsd",
        ):
            with self.subTest(url=url):
                self.assertFalse(normalize_reference(url)[1])

    def test_extract_and_dedup(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "input.xml"
            path.write_text(f"""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
                xmlns:xl="http://www.w3.org/1999/xlink">
                <xs:import schemaLocation="{GOOD}"/>
                <xs:include schemaLocation="local.xsd"/>
                <xs:annotation xl:href="{GOOD}#A"/>
                <xs:annotation xl:href="https://evil.com/e.xsd"/>
                </xs:schema>""", encoding="utf-8")
            self.assertEqual(references(path), ({GOOD}, {"https://evil.com/e.xsd"}))

    def test_dtd_rejected(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "input.xml"
            path.write_text("<!DOCTYPE x [<!ENTITY e SYSTEM 'file:///x'>]><x/>")
            with self.assertRaises(ValueError):
                references(path)

    def test_cache_reuse_and_offline_verification(self):
        calls = []
        def loader(url, *, online, user_agent):
            calls.append(online)
            return len(calls) >= 2, "missing"
        rows = prepare_urls([GOOD, GOOD], "Test test@example.com", loader)
        self.assertEqual(calls, [False, True, False])
        self.assertEqual(rows[0]["status"], "prepared")

    def test_legacy_http_never_loaded_online(self):
        calls = []
        def loader(url, *, online, user_agent):
            calls.append(online)
            return False, "missing"
        rows = prepare_urls(["http://www.xbrl.org/a.xsd"], "Test test@example.com", loader)
        self.assertEqual(calls, [False])
        self.assertEqual(rows[0]["status"], "failed")

    def test_failed_offline_verification(self):
        calls = []
        def loader(url, *, online, user_agent):
            calls.append(online)
            return online, "cache missing"
        rows = prepare_urls([GOOD], "Test test@example.com", loader)
        self.assertEqual(calls, [False, True, False])
        self.assertEqual(rows[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
