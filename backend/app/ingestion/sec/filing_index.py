"""Parse official filing indexes; all downloads remain within the filing directory."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import httpx
from lxml import html

from app.ingestion.sec.filing_discovery import (
    DiscoveryError, archive_base, checked_filename, index_url,
)

POLICY_VERSION = "sec-inventory-v1"
XBRL_TYPES = {"EX-101.SCH", "EX-101.CAL", "EX-101.DEF", "EX-101.LAB", "EX-101.PRE", "EX-101.INS"}
HTML_EXT = {".htm", ".html", ".xhtml"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
EXHIBIT_KEYWORDS = re.compile(
    r"agreement|contract|credit|financ|loan|debt|merger|acquisition|"
    r"purchase|lease|material|employment|compensation|equity|award|"
    r"press release|earnings|results|financial statements|presentation",
    re.I,
)


@dataclass(frozen=True)
class FileEntry:
    filename: str
    sec_type: str
    description: str
    url: str
    announced_size: int | None
    role: str
    selected: bool
    reason: str


def _ext(name: str) -> str:
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def scoped_filename(href: str, base: str) -> str:
    """Unwrap SEC iXBRL viewer links but never download the viewer."""
    candidate = urlsplit(urljoin(base, href))
    if candidate.path in ("/ix", "/ixviewer/doc/action"):
        if candidate.scheme != "https" or candidate.netloc != "www.sec.gov":
            raise DiscoveryError("Unexpected viewer origin.")
        docs = parse_qs(candidate.query).get("doc", [])
        if len(docs) != 1:
            raise DiscoveryError("Invalid iXBRL viewer reference.")
        candidate = urlsplit(urljoin(base, docs[0]))
    expected = urlsplit(base)
    decoded = unquote(candidate.path)
    if (candidate.scheme != "https" or candidate.netloc != expected.netloc
        or candidate.query or candidate.fragment or not decoded.startswith(expected.path)):
        raise DiscoveryError(f"File is outside this SEC filing: {href!r}")
    return checked_filename(decoded[len(expected.path):])


def classify(name: str, sec_type: str, description: str, primary: str) -> tuple[str, bool, str]:
    ext = _ext(name)
    typ = sec_type.strip().upper()
    if name == primary:
        if ext not in HTML_EXT | {".pdf", ".txt"}:
            raise DiscoveryError(f"Unsupported primary document: {name}")
        return "primary", True, "primary document from Submissions"
    if typ in XBRL_TYPES and ext in {".xml", ".xsd"}:
        return "xbrl", True, "local taxonomy/instance dependency"
    if ext == ".xml" and ("EXTRACTED XBRL INSTANCE" in description.upper() or name.lower().endswith("_htm.xml")):
        return "xbrl", True, "independent XBRL validation; not a second financial fact import"
    if ext in IMAGE_EXT or typ == "GRAPHIC":
        return "images", False, "deferred until a selected HTML document references it"
    if typ == "EX-21" or typ.startswith("EX-21."):
        return "exhibits", ext in HTML_EXT | {".pdf", ".txt"}, "declared subsidiaries"
    if typ == "EX-10" or typ.startswith("EX-10.") or typ == "EX-99" or typ.startswith("EX-99."):
        # Many indexes use only 'EXHIBIT 10.1'. Do not treat ambiguous metadata as irrelevant.
        generic = not description.strip() or bool(re.fullmatch(r"(?:EXHIBIT\s+|EX[- ]?)?[0-9.]+", description.strip(), re.I))
        relevant = bool(EXHIBIT_KEYWORDS.search(description)) or generic
        return "exhibits", relevant and ext in HTML_EXT | {".pdf", ".txt"}, (
            "potential material exhibit; semantic relevance checked during parsing" if relevant
            else "not relevant according to index description"
        )
    return "other", False, "outside policy (e.g. certifications, consent, complete submission, other exhibit)"


def parse_index(content: bytes, cik: str, accession: str, primary: str) -> list[FileEntry]:
    base = archive_base(cik, accession)
    root = html.fromstring(content, parser=html.HTMLParser(no_network=True, recover=True))
    files: dict[str, FileEntry] = {}
    for table in root.xpath("//table"):
        header = [" ".join(x.text_content().split()).lower() for x in table.xpath(".//tr[1]/th")]
        if not {"document", "description", "type", "size"}.issubset(header):
            continue
        for row in table.xpath(".//tr[td]"):
            cells = row.xpath("./td")
            if len(cells) < len(header):
                continue
            def cell(key: str):
                return cells[header.index(key)]
            links = cell("document").xpath(".//a[@href]")
            if not links:
                continue
            desc = " ".join(cell("description").text_content().split())
            typ = cell("type").text_content().strip()
            # The complete submission .txt may point outside the current filing
            # directory. It is intentionally excluded by policy.
            if "COMPLETE SUBMISSION TEXT FILE" in desc.upper():
                complete_url = urljoin(base, links[0].get("href"))
                name = checked_filename(urlsplit(complete_url).path.rsplit("/", 1)[-1])
                files[name] = FileEntry(name, typ, desc, complete_url, None, "other", False,
                                        "complete submission text excluded to avoid duplication")
                continue
            name = scoped_filename(links[0].get("href"), base)
            raw_size = cell("size").text_content().strip().replace(",", "")
            size = int(raw_size) if raw_size.isascii() and raw_size.isdigit() else None
            role, selected, reason = classify(name, typ, desc, primary)
            entry = FileEntry(name, typ, desc, base + name, size, role, selected, reason)
            if name in files and files[name] != entry:
                raise DiscoveryError(f"Ambiguous file index: {name}")
            files[name] = entry
    if primary not in files or not files[primary].selected:
        raise DiscoveryError(f"Primary document '{primary}' absent from SEC filing index.")
    return list(files.values())


def fetch_index(client, cik: str, accession: str, primary: str):
    url = index_url(cik, accession)
    try:
        response = client.get(url)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        url = url.removesuffix(".htm") + ".html"
        response = client.get(url)
    raw = response.content
    if len(raw) > 16 * 1024 * 1024:
        raise DiscoveryError("Filing index exceeds size limit.")
    return url, raw, parse_index(raw, cik, accession, primary)


def manifest_bytes(cik: str, accession: str, source_url: str, entries: list[FileEntry]) -> bytes:
    return json.dumps(
        {"policy_version": POLICY_VERSION, "cik": cik, "accession": accession,
         "source_url": source_url, "files": [asdict(entry) for entry in entries]},
        indent=2, ensure_ascii=False, sort_keys=True,
    ).encode("utf-8")


def referenced_images(content: bytes, cik: str, accession: str) -> list[str]:
    base = archive_base(cik, accession)
    root = html.fromstring(content, parser=html.HTMLParser(no_network=True, recover=True))
    names: set[str] = set()
    for img in root.xpath("//img[@src]"):
        try:
            name = scoped_filename(img.get("src"), base)
        except (DiscoveryError, ValueError):
            continue
        if _ext(name) not in IMAGE_EXT:
            continue
        if re.search(r"(?:^|[_.-])(logo|spacer|icon|pixel)(?:[_.-]|$)", name, re.I):
            continue
        names.add(name)
    if len(names) > 200:
        raise DiscoveryError("Too many referenced images; review before downloading.")
    return sorted(names)
