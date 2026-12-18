import unittest
from app.ingestion.sec.filing_discovery import DiscoveryError, archive_base
from app.ingestion.sec.filing_index import parse_index, referenced_images, scoped_filename

CIK = "0000320193"
ACCESSION = "0000320193-25-000079"
BASE = archive_base(CIK, ACCESSION)
TABLE = """<html><table><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>10-K</td><td><a href="/ix?doc=/Archives/edgar/data/320193/000032019325000079/aapl.htm">aapl.htm</a></td><td>10-K</td><td>150</td></tr>
<tr><td>2</td><td>Subsidiaries</td><td><a href="subs.htm">subs.htm</a></td><td>EX-21.1</td><td>42</td></tr>
<tr><td>3</td><td>Certification</td><td><a href="cert.htm">cert.htm</a></td><td>EX-31.1</td><td>42</td></tr>
<tr><td>4</td><td>SCHEMA</td><td><a href="aapl.xsd">aapl.xsd</a></td><td>EX-101.SCH</td><td>42</td></tr>
<tr><td>5</td><td>GRAPHIC</td><td><a href="chart.png">chart.png</a></td><td>GRAPHIC</td><td>42</td></tr>
<tr><td>6</td><td>EXTRACTED XBRL INSTANCE DOCUMENT</td><td><a href="aapl_htm.xml">aapl_htm.xml</a></td><td>XML</td><td>50</td></tr>
</table></html>""".encode()


class FilingIndexTests(unittest.TestCase):
    def test_manifest_policy_and_ixbrl(self):
        entries = {entry.filename: entry for entry in parse_index(TABLE, CIK, ACCESSION, "aapl.htm")}
        self.assertEqual(entries["aapl.htm"].url, BASE + "aapl.htm")
        self.assertTrue(entries["subs.htm"].selected)
        self.assertTrue(entries["aapl.xsd"].selected)
        self.assertTrue(entries["aapl_htm.xml"].selected)
        self.assertFalse(entries["cert.htm"].selected)
        self.assertFalse(entries["chart.png"].selected)

    def test_missing_primary_is_failure(self):
        with self.assertRaises(DiscoveryError):
            parse_index(TABLE, CIK, ACCESSION, "missing.htm")

    def test_outside_filing_is_rejected(self):
        for link in ("https://example.com/x.htm", "../evil.htm", "%2e%2e/x.htm",
                     "/Archives/edgar/data/123/other/file.htm", "/ix?doc=https://elsewhere.com/foo.htm"):
            with self.subTest(link=link), self.assertRaises(DiscoveryError):
                scoped_filename(link, BASE)

    def test_referenced_images_only(self):
        source = b'<html><img src="chart.png"><img src="chart.png"><img src="logo_apple.jpg"><img src="https://external.example/evil.png"><img src="../other.gif"></html>'
        self.assertEqual(referenced_images(source, CIK, ACCESSION), ["chart.png"])
