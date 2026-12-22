import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from decimal import Decimal
from PIL import Image
from app.processing.contracts import Source
from app.processing.html_parser import numeric,parse_html
from app.processing.xbrl_parser import parse_instance,xml_tree
from app.processing.images import analyze
from app.processing.pipeline import process_filing,fingerprint

BASE="https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/"
def source(name,body,role="primary",mime="text/html",id="doc"):
    return Source(document_id=id,filing_id="filing",accession="0000320193-25-000079",cik="0000320193",ticker="AAPL",
                  fiscal_year=2025,form_type="10-K",filename=name,url=BASE+name,storage_key="raw/"+name,
                  sha256=hashlib.sha256(body).hexdigest(),role=role,mime_type=mime)

HTML=b"""<html><head><script>forbidden()</script></head><body>
<ix:header><ix:hidden>HIDDEN SECRET 777</ix:hidden></ix:header>
<h2 id="risk">Item 1A. Risk Factors</h2>
<p>We face <b>competition</b>. <ix:nonfraction name="a:Revenue" contextRef="c">100</ix:nonfraction></p>
<p style="display:none">HIDE</p>
<p>USD in millions</p>
<table><caption>Revenue</caption><thead><tr><th rowspan="2">Metric</th><th colspan="2">Year ended</th></tr><tr><th>2025</th><th>2024</th></tr></thead>
<tr><td>Revenue</td><td>1,200</td><td>(500)</td></tr><tr><td>Missing</td><td>15.1%</td><td>&#8212;</td></tr></table>
<a href="#risk">Jump</a><a href="annex.htm">Exhibit</a><a href="https://example.org/">external</a>
<figure><img src="chart.jpg" alt="Chart"><figcaption>Revenue trend</figcaption></figure>
</body></html>"""
INSTANCE=b"""<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:gaap="urn:gaap" xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<context id="c"><entity><identifier scheme="http://www.sec.gov/CIK">0000320193</identifier></entity><period><startDate>2024-10-01</startDate><endDate>2025-09-30</endDate></period></context>
<unit id="u"><measure>iso4217:USD</measure></unit>
<gaap:Revenue contextRef="c" unitRef="u" decimals="-3" id="f1">1000</gaap:Revenue>
<gaap:Revenue contextRef="c" unitRef="u" decimals="-3" id="f2">1000.0</gaap:Revenue>
<gaap:Revenue contextRef="c" unitRef="u" decimals="-3" id="f3">3000</gaap:Revenue>
<gaap:Name contextRef="c" id="f4">Apple</gaap:Name>
<gaap:Unknown contextRef="c" unitRef="u" xsi:nil="true"/>
</xbrl>"""
class MemoryStore:
    def __init__(self,objects):self.objects=dict(objects)
    def download_file(self,key,path):Path(path).write_bytes(self.objects[key])
    def upload_file(self,path,key,mime):self.objects[key]=Path(path).read_bytes()

class ProcessingTests(unittest.TestCase):
    def parse(self):
        s=source("report.htm",HTML)
        annex=source("annex.htm",b"x","exhibits",id="annex")
        img=source("chart.jpg",b"x","images","image/png","img")
        with TemporaryDirectory() as d:
            p=Path(d)/"report.htm";p.write_bytes(HTML)
            return parse_html(p,s,{x.url:x for x in (s,annex,img)})
    def test_headingless_exhibit(self):
        payload = b"<html><body><p>Subsidiaries of Example</p><table><tr><td>Example Ltd</td><td>UK</td></tr></table></body></html>"

        for role in ("primary", "exhibits"):
            with TemporaryDirectory() as d:
                src = source("report.htm", payload, role=role)
                path = Path(d) / src.filename
                path.write_bytes(payload)

                result = parse_html(path, src, {src.url: src})

            self.assertTrue(result.blocks)
            self.assertEqual(len(result.tables), 1)
            self.assertEqual(
                "no section headings identified; review" in result.warnings,
                role == "primary"
            )

        with TemporaryDirectory() as d:
            empty = b"<html><body></body></html>"
            src = source("empty.htm", empty, role="exhibits")
            path = Path(d) / src.filename
            path.write_bytes(empty)
            result = parse_html(path, src, {src.url: src})

        self.assertIn("no visible blocks", result.warnings)

    def test_numeric(self):
        self.assertEqual(numeric("(1,200.25)"),(Decimal("-1200.25"),None))
        self.assertEqual(numeric("15.1%"),(Decimal("15.1"),"%"))
        self.assertEqual(numeric("—"),(None,None))
        self.assertIsNone(numeric("FY 2025")[0])
    def test_html_text_and_hidden(self):
        d=self.parse();text=" ".join(b.text for b in d.blocks)
        self.assertIn("We face competition. 100",text)
        self.assertNotIn("HIDDEN",text);self.assertNotIn("HIDE",text);self.assertNotIn("forbidden",text)
        self.assertEqual(d.blocks[0].section,"Item 1A. Risk Factors")
    def test_table_spans_and_nulls(self):
        t=self.parse().tables[0]
        self.assertEqual(len(t.rows),4);self.assertEqual(len(t.rows[0]),3)
        self.assertEqual(t.rows[1][0].text,"Metric")
        self.assertTrue(t.rows[1][0].covered)
        self.assertEqual(t.header_paths[1],["Year ended","2025"])
        self.assertEqual(t.rows[2][1].numeric_value,Decimal("1200"))
        self.assertEqual(t.rows[2][2].numeric_value,Decimal("-500"))
        self.assertIsNone(t.rows[3][2].numeric_value)
    def test_links_and_image_occurrence(self):
        d=self.parse()
        self.assertEqual({l.kind for l in d.links},{"internal","local_image","local_document","external"})
        self.assertEqual(d.images[0].target_document_id,"img")
        self.assertEqual(d.images[0].caption,"Revenue trend")
        self.assertEqual(d.images[0].section,"Item 1A. Risk Factors")
        self.assertTrue(next(l for l in d.links if l.kind=="internal").target_xpath)
    def test_xbrl_dedup_conflicts(self):
        s=source("instance.xml",INSTANCE,"xbrl","application/xml","instance")
        with TemporaryDirectory() as d:
            p=Path(d)/s.filename;p.write_bytes(INSTANCE)
            facts=parse_instance(p,s)
        self.assertEqual(len(facts),4)
        revenue=[f for f in facts if f["concept_name"]=="Revenue"]
        self.assertEqual(len(revenue),2);self.assertTrue(all(f["possible_conflict"] for f in revenue))
        self.assertEqual(revenue[0]["source_ids"],["f1","f2"])
        self.assertEqual(revenue[0]["period_end"],"2025-09-30")
        self.assertTrue(next(f for f in facts if f["concept_name"]=="Unknown")["is_nil"])
    def test_dtd_rejected(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"bad.xml";p.write_text('<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]><x>&a;</x>')
            with self.assertRaises(ValueError):xml_tree(p)
    def test_image_real_format(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"chart.jpg";Image.new("RGB",(200,100),"white").save(p,format="PNG")
            result=analyze(p,p.name,[],use_ocr=False)
            self.assertEqual(result["format"],"PNG")
            self.assertTrue(result["relevant"])
    def test_vision_mock_and_conservative_retention(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"chart.png";Image.new("RGB",(300,150),"white").save(p)
            with patch("app.processing.images.ocr",return_value={"text":"2025 Revenue","words":[]}),patch("app.processing.images.vision",return_value={"image_type":"line_chart","description":"Rising trend","relevant":False,"uncertainty":"unclear"}):
                out=analyze(p,p.name,[],model="test")
            self.assertEqual(out["image_type"],"line_chart")
            self.assertTrue(out["relevant"])
    def test_full_fixture_pipeline(self):
        payload=b"<html><body><h2>Item 1. Business</h2><p>Text</p></body></html>"
        s=source("report.htm",payload)
        x=source("instance.xml",INSTANCE,"xbrl","application/xml","instance")
        objects={s.storage_key:payload,x.storage_key:INSTANCE}
        store=MemoryStore(objects)
        settings={"ocr":False,"vision_model":None}
        with patch("app.processing.pipeline.validate_arelle",return_value={"status":"validated"}):
            a=process_filing([s,x],store,settings)
            b=process_filing([x,s],store,settings)
        self.assertEqual(a["fingerprint"],b["fingerprint"])
        self.assertEqual(a["report_key"],b["report_key"])
        self.assertEqual(a["report"]["completeness"],"complete")
        self.assertTrue(any(w.get("severity") == "advisory" for w in a["report"]["warnings"]))
        self.assertEqual(a["report"]["possible_fact_conflicts"],2)

        with patch("app.processing.pipeline.validate_arelle",return_value={"status":"validation_error"}):
            c=process_filing([s,x],store,settings)

        self.assertEqual(c["report"]["completeness"],"review_required")
        self.assertEqual(a["report"]["facts"],4)
        self.assertTrue(all(store.objects[k]==v for k,v in objects.items()))
    def test_sha_mismatch(self):
        s=source("report.htm",HTML)
        with self.assertRaisesRegex(ValueError,"SHA256 mismatch"):
            process_filing([s],MemoryStore({s.storage_key:b"tampered"}),{"ocr":False})
    def test_fingerprint_version_settings(self):
        s=source("report.htm",HTML)
        self.assertNotEqual(fingerprint([s],{"ocr":False}),fingerprint([s],{"ocr":True}))
