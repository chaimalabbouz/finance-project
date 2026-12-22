from app.processing.image_cache import cache_key, load, store
from app.processing.images import vision_skip_reason
from app.processing.run_policy import should_skip_existing
from app.processing.pipeline import fingerprint
from app.processing.contracts import Source


def test_image_cache_round_trip_and_context_sensitive_key(tmp_path):
    context = [{"caption": "Revenue trend", "alt": "Line chart"}]
    key = cache_key("a" * 64, use_ocr=True, model="qwen2.5vl:3b",
                    vision_mode="all", occurrences=context, dependencies={"pillow": "13"})
    result = {"image_type": "line_chart", "relevant": True, "ocr_status": "complete", "vision_status": "complete"}
    assert store(tmp_path, key, result) is True
    assert load(tmp_path, key) == result
    other = cache_key("a" * 64, use_ocr=True, model="qwen2.5vl:3b",
                      vision_mode="all", occurrences=[{"caption": "Logo"}],
                      dependencies={"pillow": "13"})
    assert other != key
    assert load(tmp_path, other) is None


def test_corrupt_cache_is_a_miss(tmp_path):
    key = "b" * 64
    path = tmp_path / key[:2] / f"{key}.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    assert load(tmp_path, key) is None


def test_selective_vision_skips_only_obvious_decorative_assets():
    assert vision_skip_reason(
        "company_logo.png", [], "", {"width": 240, "height": 160}
    ) == "decorative_filename_or_caption"
    assert vision_skip_reason(
        "figure.png", [], "2025 Revenue $1,200 2024 $900",
        {"width": 800, "height": 500}
    ) is None
    assert vision_skip_reason(
        "small.png", [], "", {"width": 64, "height": 64}
    ) == "very_small_image_without_text"


def test_retry_review_does_not_reprocess_complete_runs():
    assert should_skip_existing("complete", retry_review=True) is True
    assert should_skip_existing("review_required", retry_review=False) is True
    assert should_skip_existing("review_required", retry_review=True) is False
    assert should_skip_existing("failed", retry_review=False) is False


def test_fingerprint_ignores_operational_performance_settings():
    src = Source(
        document_id="doc", filing_id="filing", accession="0000320193-25-000079",
        cik="0000320193", ticker="AAPL", form_type="10-K", fiscal_year=2025,
        filename="report.htm", url="https://www.sec.gov/report.htm",
        storage_key="raw/report.htm", sha256="a" * 64, mime_type="text/html", role="primary",
    )
    base = {"ocr": True, "vision_model": None, "vision_mode": "all"}
    faster = {**base, "verify_artifacts": False, "image_cache_dir": "D:/cache"}
    assert fingerprint([src], base) == fingerprint([src], faster)


def test_pipeline_reuses_persistent_image_analysis_cache(tmp_path):
    import hashlib
    from pathlib import Path
    from PIL import Image
    from unittest.mock import patch
    from app.processing.contracts import Source
    from app.processing.pipeline import process_filing

    base_url = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/"
    html = (b'<html><body><h2>Item 1. Business</h2><figure>'
            b'<img src="chart.png" alt="Revenue chart"><figcaption>Revenue trend</figcaption>'
            b'</figure></body></html>')
    image_path = tmp_path / "chart.png"
    Image.new("RGB", (320, 180), "white").save(image_path)
    image_bytes = image_path.read_bytes()

    def make_source(doc_id, name, body, role, mime):
        return Source(
            document_id=doc_id, filing_id="filing", accession="0000320193-25-000079",
            cik="0000320193", ticker="AAPL", form_type="10-K", fiscal_year=2025,
            filename=name, url=base_url + name, storage_key="raw/" + name,
            sha256=hashlib.sha256(body).hexdigest(), mime_type=mime, role=role,
        )

    primary = make_source("primary", "report.htm", html, "primary", "text/html")
    image_source = make_source("image", "chart.png", image_bytes, "images", "image/png")

    class Store:
        def __init__(self):
            self.objects = {"raw/report.htm": html, "raw/chart.png": image_bytes}
        def download_file(self, key, path):
            Path(path).write_bytes(self.objects[key])
        def upload_file(self, path, key, content_type):
            self.objects[key] = Path(path).read_bytes()

    store = Store()
    options = {
        "ocr": False, "vision_model": "test", "vision_mode": "all",
        "image_cache_dir": str(tmp_path / "image-cache"), "verify_artifacts": False,
        "dependencies": {},
    }
    fake_analysis = {
        "format": "PNG", "width": 320, "height": 180, "image_type": "line_chart",
        "relevant": True, "ocr_status": "complete", "vision_status": "complete",
    }
    with patch("app.processing.pipeline.analyze", return_value=fake_analysis) as mocked:
        first = process_filing([primary, image_source], store, options)
        second = process_filing([primary, image_source], store, options)

    assert mocked.call_count == 1
    assert first["report"]["image_analysis_cache"]["writes"] == 1
    assert second["report"]["image_analysis_cache"]["hits"] == 1


def test_default_vision_mode_preserves_legacy_fingerprint():
    src = Source(
        document_id="doc", filing_id="filing", accession="0000320193-25-000079",
        cik="0000320193", ticker="AAPL", form_type="10-K", fiscal_year=2025,
        filename="report.htm", url="https://www.sec.gov/report.htm",
        storage_key="raw/report.htm", sha256="a" * 64, mime_type="text/html", role="primary",
    )
    legacy = {"ocr": True, "vision_model": None}
    current = {**legacy, "vision_mode": "all", "verify_artifacts": False,
               "image_cache_dir": ".cache/fingraph/image-analysis"}
    assert fingerprint([src], legacy) == fingerprint([src], current)
