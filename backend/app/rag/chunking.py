"""Découpage guidé par la structure du document.

Fonctions pures : elles ne lisent ni Postgres ni MinIO, donc elles se testent facilement.
- Texte : les paragraphes d'une même section sont regroupés, jamais ceux de deux sections.
- Tableau : un tableau = un chunk. S'il est trop long, on coupe entre deux lignes
  et on répète le titre et les colonnes.
- Chaque chunk reçoit une ligne de contexte : entreprise | type | période | section.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid5

from langchain_text_splitters import RecursiveCharacterTextSplitter

from .companies import display
from .config import ChunkingSettings

CHUNK_NAMESPACE = UUID("6f0f2a5e-6a55-4d0c-9d0e-0d6c3a3f7b11")
BULLET = re.compile(r"^[•●▪◦·○■o–-]$")
PAGE_NUMBER = re.compile(r"^(?:page\s+)?[-–—]?\s*(?:[a-z]{1,2}-)?\d{1,4}\s*[-–—]?$", re.I)
PAGE_NOISE = re.compile(r"^(?:part\s+[ivx]+|item\s+\d{1,2}[a-c]?\.?|(?:back to\s+)?table of contents|\*\s*\*\s*\*)$", re.I)
PAGE_FOOTER = re.compile(r"^(?:(?P<first>\d{1,3})\s*\|?\s*)?(?P<base>\D.*?)\s*(?:\|?\s*(?P<last>\d{1,3}))?$")
FOOTER_WORDS = re.compile(r"\||form\s+(?:10|8)-?[kq]|(?:annual|quarterly) report", re.I)
SEE_NOTES = re.compile(r"^(?:see|the) (?:accompanying|notes to)\b.{0,60}\bnotes?\b.{0,80}$|"
                       r"^the (?:accompanying )?notes to .{0,60}financial statements.{0,20} are an integral part.{0,40}$", re.I)
SCALE_NOTE = re.compile(r"\bin (?:thousands|millions|billions)\b", re.I)
EXCEPTION = re.compile(r"\bexcept|unless otherwise|otherwise (?:noted|stated|indicated)", re.I)
SHARE_ROW = re.compile(r"\bper[- ](?:\w+[- ])?share\b|\bshares?\b(?!-).*\b(?:outstanding|authorized|issued|repurchased|purchased|used|granted|vested)\b"
                       r"|\b(?:average|number of|diluted|basic)\b.*\bshares\b", re.I)
SHARES_SCALE = re.compile(r"\bshares?\b[^.;]{0,40}\bin (?:thousands|millions|billions)\b", re.I)
CHECK_UNIT = "[unit to check]"
YEAR = re.compile(r"(?:19|20)\d\d")
QUANTITY = re.compile(r"\(?[$€£]?\s*\d[\d,.]*\)?\s*(?:%|x|years?|months?|days?|pts|bps)?", re.I)
OWN_UNIT = re.compile(r"\([^)]*\b(?:dollars?|cents|thousands|millions|billions)\b[^)]*\)|\(\$[\d.,]+ (?:per|a) |"
                      r"\bpar value\b|\bpaid[- ]in\b", re.I)
SEPARATOR = re.compile(r"[_=*\-–—\s]{5,}")
CONTENTS_PREFIX = re.compile(r"^(?:(?:financial\s+)?table of contents\b\s*)+(?:[–—-]\s*)?", re.I)
CHECKBOX = re.compile(r"[☐☒☑]")
TOC_LINE = re.compile(r"^(?:part\s+[ivx]+|item\s+\d|note\s+\d|signatures?\b).{0,160}?\s\d{1,3}$", re.I)
FOOTNOTE = re.compile(r"^\(\s*(?:[a-z]{1,2}|\d{1,2})\s*\)|^\*|^†", re.I)
COVER_FORMULA = re.compile(r"^(?:indicate by check mark|if (?:an emerging growth company|securities are registered)\b.*check mark)", re.I)
SGML_HEADER = re.compile(r"/(?:type|sequence|filename|description|title)$")
SIGNATURES = re.compile(r"(?:^|>\s*)signatures?\s*$", re.I)
SCALE_NAMES = {1: "units", 10**3: "thousands", 10**6: "millions", 10**9: "billions"}
TITLE_ONLY = "titre seul dans un tableau"
NO_SCALE = "montants sans échelle écrite"
BEFORE_NUMBER = {"$", "€", "£", "¥", "US$", "(", "$("}
NOTE_MARK = re.compile(r"^(?:\(\s*[a-z]{1,2}\s*\)[\s,]*)+$")
AFTER_NUMBER = {")", "%", ")%", "%)", "pts", "bps", "x"}


@dataclass
class FilingInfo:
    filing_id: str
    run_id: str
    accession: str
    cik: str
    company: str
    ticker: str | None
    form_type: str
    fiscal_year: int | None
    fiscal_period: str | None
    filing_date: str
    report_date: str | None

    @property
    def label(self) -> str:
        name, ticker = display(self.cik, self.company, self.ticker)
        return f"{name} ({ticker})" if ticker else name

    @property
    def period(self) -> str:
        """L'exercice pour un 10-K ou un 10-Q, la date pour un 8-K."""
        if self.form_type.startswith("8-K"):
            return self.filing_date
        return " ".join(str(part) for part in (self.fiscal_year, self.fiscal_period) if part)


@dataclass
class DocumentInput:
    document_id: str
    url: str
    filename: str
    role: str
    blocks: list[dict[str, Any]]
    tables: dict[str, dict[str, Any]]
    images: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Chunk:
    id: str
    document_id: str
    position: int
    kind: str                 # text, table ou image
    section: str | None
    title: str | None
    context: str
    content: str
    metadata: dict[str, Any]

    @property
    def embedding_text(self) -> str:
        return f"{self.context}\n{self.content}"


@dataclass
class Excluded:
    reason: str
    text: str


@dataclass
class Result:
    chunks: list[Chunk] = field(default_factory=list)
    excluded: list[Excluded] = field(default_factory=list)


def squeeze(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


# --- lignes à enlever ----------------------------------------------------------------------


def page_footers(texts: list[str]) -> set[int]:
    """« Apple Inc. | 2025 Form 10-K | 30 » : même texte sur plusieurs pages, avec un numéro qui augmente."""
    found: dict[str, list[tuple[int, int]]] = {}
    for i, text in enumerate(texts):
        match = PAGE_FOOTER.match(text) if 0 < len(text) <= 120 and FOOTER_WORDS.search(text) else None
        if match and (match["first"] or match["last"]):
            found.setdefault(match["base"].rstrip(" |"), []).append((i, int(match["last"] or match["first"])))
    footers = set()
    for lines in found.values():
        numbers = [number for _, number in lines]
        if len(set(numbers)) >= 3 and numbers == sorted(numbers):
            footers.update(i for i, _ in lines)
    return footers


def noise_blocks(blocks: list[dict[str, Any]]) -> dict[int, str]:
    """Numéros de page, en-têtes répétés en haut des pages et lignes de sommaire."""
    texts = [squeeze(block.get("text")) for block in blocks]
    pages = {i for i, text in enumerate(texts) if blocks[i]["type"] != "table" and PAGE_NUMBER.match(text)}
    footers = {i for i in page_footers(texts) if blocks[i]["type"] not in ("table", "image")}
    pages |= footers
    near_page = {i + step for i in pages for step in range(-2, 4)}
    counts = Counter(text for text in texts if 0 < len(text) <= 120)
    beside = Counter(texts[i] for i in near_page if 0 <= i < len(texts))
    noise = {}
    for i, text in enumerate(texts):
        if blocks[i]["type"] in ("table", "image") or not text:
            continue
        if SGML_HEADER.search(blocks[i].get("xpath") or ""):
            noise[i] = "en-tête technique SEC"
        elif SEPARATOR.fullmatch(text):
            noise[i] = "ligne de séparation"
        elif COVER_FORMULA.match(text):
            noise[i] = "formule de la page de garde"
        elif i in pages:
            noise[i] = "pied de page" if i in footers else "numéro de page"
        elif SEE_NOTES.match(text):
            noise[i] = "renvoi aux notes"
        elif PAGE_NOISE.match(text) and (counts[text] >= 3 or i in near_page):
            noise[i] = "en-tête de page répété"
        elif counts[text] >= 3 and beside[text] >= 0.7 * counts[text] and not BULLET.match(text):
            noise[i] = "en-tête de page répété"
    lines = [i for i, text in enumerate(texts) if TOC_LINE.match(text)]
    for i in lines:
        if sum(abs(i - other) <= 6 for other in lines) >= 5:
            noise.setdefault(i, "sommaire")
    return noise


# --- tableaux ------------------------------------------------------------------------------


def visible_cells(row: list[dict[str, Any] | None]) -> list[tuple[int, str]]:
    return [(c["col"], squeeze(c["text"])) for c in row if c and not c.get("covered") and squeeze(c["text"])]


def is_toc_table(table: dict[str, Any]) -> bool:
    """Sommaire : presque toutes les lignes finissent par un numéro de page qui ne diminue jamais."""
    if not re.search(r"\b(?:pages?|items?|part|contents|index)\b", " ".join(
            text for row in table["rows"] for _, text in visible_cells(row)), re.I):
        return False
    pages, filled = [], 0
    for row in table["rows"]:
        cells = visible_cells(row)
        if not cells:
            continue
        filled += 1
        last = cells[-1][1]
        other_numbers = any(re.search(r"^\W*\d[\d,.]*\W*$", text) for _, text in cells[1:-1])
        if len(cells) >= 2 and not other_numbers and re.fullmatch(r"(?:[A-Z]-)?\d{1,3}(?:\s*[-–]\s*\d{1,3})?", last):
            pages.append(int(re.search(r"\d+", last).group()))
    return len(pages) >= 5 and len(pages) >= 0.6 * filled and pages == sorted(pages) and pages[-1] - pages[0] >= 5


def clean_table(table: dict[str, Any]) -> dict[str, Any]:
    """Enlève « Table of Contents » du titre et rend au tableau les lignes de chiffres prises pour un en-tête."""
    table = {**table, "title": CONTENTS_PREFIX.sub("", squeeze(table.get("title"))) or None}
    wrong = set()
    for i in table.get("header_rows") or []:
        cells = visible_cells(table["rows"][i])
        values = [text for _, text in cells[1:]]
        if (values and cells[0][0] == 0 and re.search(r"[^\W\d_]{3}", cells[0][1])
                and all(QUANTITY.fullmatch(text) and not YEAR.fullmatch(text) for text in values)):
            wrong.add(i)       # « Operating leases | 7.8 years | 8.7 years »
    if wrong:
        headers = [i for i in table["header_rows"] if i not in wrong]
        table["header_rows"] = headers
        width = len(table.get("header_paths") or [])
        table["header_paths"] = [
            list(dict.fromkeys(squeeze(row[j]["text"]) for row in (table["rows"][i] for i in headers)
                               if j < len(row) and row[j] and squeeze(row[j]["text"]))) for j in range(width)]
    return table


def table_columns(table: dict[str, Any]) -> list[tuple[list[str], list[int]]]:
    """Regroupe les colonnes techniques « $ », montant et « ) » en une seule colonne lisible."""
    rows = table["rows"]
    width = max((len(row) for row in rows), default=0)
    paths = [list(path) for path in table.get("header_paths") or []]
    paths += [[] for _ in range(width - len(paths))]
    headers = set(table.get("header_rows") or [])
    body = [dict(visible_cells(row)) for i, row in enumerate(rows) if i not in headers]
    values = [{line[j] for line in body if j in line} for j in range(width)]

    groups: list[tuple[list[str], list[int]]] = []
    for j in range(width):
        if not values[j] and not paths[j]:
            continue
        if groups:
            path, columns = groups[-1]
            before = set().union(*(values[k] for k in columns))
            marks = {text for text in values[j] if NOTE_MARK.match(text)}
            if values[j] and values[j] <= AFTER_NUMBER | marks and marks:
                columns.append(j)          # colonne qui ne contient que des renvois « (a) »
                continue
            symbol = (values[j] and values[j] <= AFTER_NUMBER) or (before and before <= BEFORE_NUMBER)
            clash = any(j in line and line[j] not in AFTER_NUMBER
                        and any(k in line and line[k] not in BEFORE_NUMBER for k in columns) for line in body)
            if not clash and (symbol or path and path == paths[j]):
                columns.append(j)
                groups[-1] = (max(path, paths[j], key=len), columns)
                continue
        groups.append((paths[j], [j]))

    result: list[tuple[list[str], list[int]]] = []
    for path, columns in groups:
        name = list(dict.fromkeys(squeeze(part) for part in path if squeeze(part)))
        if any(values[k] for k in columns):
            result.append((name, columns))
        elif result and not result[-1][0] and name:
            result[-1] = (name, result[-1][1])     # l'année est écrite un peu à droite de ses montants
    return merge_label_columns(result, body)


def merge_label_columns(columns: list[tuple[list[str], list[int]]],
                        body: list[dict[int, str]]) -> list[tuple[list[str], list[int]]]:
    """Des libellés décalés vers la droite occupent plusieurs colonnes : c'est une seule colonne de libellés."""
    while len(columns) >= 3:
        (first, left), (second, right) = columns[0], columns[1]
        cells = [text for line in body for k in right if (text := line.get(k))]
        overlap = any(any(k in line for k in left) and any(k in line for k in right) for line in body)
        named = second and not all(part in path for part in second for path, _ in columns[2:])
        if overlap or named or not all(re.search(r"[^\W\d_]{3}", text) for text in cells):
            break
        columns = [(first, left + right), *columns[2:]]
    return columns


def join_cells(parts: list[str]) -> str:
    text = " ".join(parts)
    text = re.sub(r"(?<=[$€£¥(])\s+(?=[\d(.])", "", text)
    return re.sub(r"\s+(?=[)%])", "", text)


def column_paths(table: dict[str, Any], groups: list[list[int]], header: list[int]) -> list[list[str]]:
    """Noms des colonnes lus dans ces lignes d'en-tête. Une cellule fusionnée vaut pour toutes ses colonnes."""
    paths = []
    for group in groups:
        parts = []
        for i in header:
            row = table["rows"][i]
            parts += [squeeze(row[k]["text"]) for k in group if k < len(row) and row[k] and squeeze(row[k]["text"])]
        paths.append(list(dict.fromkeys(parts)))
    return paths


def format_columns(paths: list[list[str]]) -> str:
    """« A | B | C ». Un long titre commun à plusieurs colonnes voisines est écrit une seule fois : « titre: [A | B] »."""
    names, i = [], 0
    while i < len(paths):
        best = (0, 0, 0)       # longueur du titre commun, nombre de parties du titre, fin du groupe
        for size in range(1, len(paths[i]) + 1):
            end = i + 1
            while end < len(paths) and paths[end][:size] == paths[i][:size]:
                end += 1
            length = len(" ".join(paths[i][:size]))
            if end - i >= 3 and length >= 45 and (not best[1] or end == best[2]):
                best = (length, size, end)
        _, size, end = best
        if size:
            names.append(f"{' '.join(paths[i][:size]).rstrip(' :')}: [{format_columns([path[size:] for path in paths[i:end]])}]")
        else:
            end = i + 1
            names.append(" ".join(paths[i]) or "–")
        i = end
    return " | ".join(names)


def add_missing_years(paths: list[list[str]], rows: list[list[dict[str, Any] | None]]) -> list[list[str]]:
    """« October 27, » sans année : l'année est parfois écrite dans des cases décalées, une par colonne de montants."""
    if any(YEAR.search(part) for path in paths for part in path):
        return paths
    for row in rows:
        years = [text for _, text in visible_cells(row) if YEAR.fullmatch(text)]
        if len(paths) >= 2 and len(years) == len(paths) - 1:
            return [paths[0], *([*path, year] for path, year in zip(paths[1:], years))]
    return paths


def continues_header(row: list[dict[str, Any] | None], groups: list[list[int]], paths: list[list[str]]) -> bool:
    """La ligne sous un en-tête en fait partie si elle ne contient que des noms, pour des colonnes qui n'en ont pas."""
    counts = Counter(part for path in paths[1:] for part in path)
    unnamed = {k for group, path in zip(groups[1:], paths[1:]) if all(counts[part] > 1 for part in path) for k in group}
    cells = [(col, text) for col, text in visible_cells(row) if col not in groups[0]]
    return bool(cells) and all(
        YEAR.fullmatch(text) or re.search(r"[^\W\d_]", text) and text not in ("NA", "NM", "N/A") for _, text in cells
    ) and (all(col in unnamed for col, _ in cells) or len(unnamed) == sum(map(len, groups[1:])) and len(cells) >= 2)


def table_lines(table: dict[str, Any]) -> tuple[str | None, list[str], list[tuple[str, str]]]:
    """Ligne des colonnes, textes d'en-tête sans colonne, puis lignes du tableau avec leur sorte.

    Sortes : row (montants), heading (intertitre du tableau), columns (les colonnes changent de nom).
    """
    columns = table_columns(table)
    groups = [group for _, group in columns]
    headers = sorted(table.get("header_rows") or [])
    first_data = next((i for i, row in enumerate(table["rows"])
                       if i not in headers and len(visible_cells(row)) >= 2), len(table["rows"]))
    top = [i for i in headers if i < first_data]
    known = squeeze(f"{table.get('title')} {table.get('section')}").lower()
    lines: list[tuple[str, str]] = []
    pending: list[int] = []
    # Au-dessus des noms de colonnes, une ligne seule décrit tout le tableau : « (In millions, except…) ».
    above = [i for i in range(top[0] if top else 0) if len(visible_cells(table["rows"][i])) == 1]
    for i, row in enumerate(table["rows"]):
        if i in top or i in above:
            continue
        cells = dict(visible_cells(row))
        values = [join_cells([cells[k] for k in group if k in cells]) for group in groups]
        # Un tableau peut contenir un deuxième en-tête, par exemple une autre date : il faut le garder.
        if i in headers and (not values[0] or values[0].startswith("(")):
            pending.append(i)
            continue
        if pending and i - pending[-1] == 1 and len(pending) < 4 and continues_header(row, groups, column_paths(table, groups, pending)):
            pending.append(i)
            continue
        if pending:
            lines.append((f"Columns: {format_columns(column_paths(table, groups, pending))}", "columns"))
            pending = []
        filled = [value for value in values if value]
        if not filled or (len(filled) == 1 and filled[0].lower() in known):
            continue
        # Une ligne seule est un intertitre du tableau (« ASSETS »), pas une ligne de montants.
        alone = len(filled) == 1 and bool(values[0])
        heading = alone and len(filled[0]) <= 120 and not FOOTNOTE.match(filled[0])
        lines.append((filled[0] if alone else " | ".join(value or "–" for value in values), "heading" if heading else "row"))
    if pending:
        lines.append((f"Columns: {format_columns(column_paths(table, groups, pending))}", "columns"))
    paths = [path for path, _ in columns]
    if len(top) < len(headers) and top and any(kind == "columns" for _, kind in lines):
        paths = column_paths(table, groups, top)     # sans mélanger les deux en-têtes
    paths = add_missing_years(paths, [table["rows"][i] for i in top])
    names = format_columns(paths) if any(paths) else None
    written = f"{' '.join(' '.join(path) for path in paths)} {known}".lower()
    captions = [text for i in [*above, *top] for _, text in visible_cells(table["rows"][i]) if text.lower() not in written]
    return names, list(dict.fromkeys(captions)), lines


def explains_units(texts: list[str]) -> bool:
    """Une phrase dit-elle l'unité des actions, par exemple « in millions, except per-share amounts » ?"""
    return any(SCALE_NOTE.search(text) and EXCEPTION.search(text) or SHARES_SCALE.search(text) for text in texts)


def mark_units(lines: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Sans cette phrase, on ne devine pas : les lignes « actions » et « par action » sont signalées."""
    marked, under_shares = [], False
    for line, kind in lines:
        label, bar, values = line.partition(" | ")
        about_shares = bool(SHARE_ROW.search(label)) and not OWN_UNIT.search(label)
        if kind != "row":
            under_shares = about_shares
        elif bar and re.search(r"\d", values) and (about_shares or under_shares and re.match(r"basic|diluted", label, re.I)):
            line = f"{label} {CHECK_UNIT} | {values}"
        marked.append((line, kind))
    return marked


def scale_line(table: dict[str, Any], names: str | None, marked: bool) -> str | None:
    """L'échelle du tableau, sans laisser croire qu'elle vaut pour toutes les colonnes ou toutes les lignes."""
    unit = squeeze(table.get("unit_hint")).rstrip("?")
    scale = table.get("scale_hint")
    if not scale:
        return "Scale of amounts not stated in the document" if has_scale_warning(table) else None
    text = f"Amounts in {SCALE_NAMES.get(scale, f'multiples of {scale}')}{f' of {unit}' if unit else ''}"
    first, *others = (names or "").split(" | ")
    if "[" not in (names or "") and not SCALE_NOTE.search(f"{first} {table.get('title')}"):
        said = [bool(SCALE_NOTE.search(name)) for name in others]
        if any(said) and not all(said):
            text += ", only in the columns that say so"
    if marked:
        text += f". {CHECK_UNIT}: the document does not say here if this scale applies to the row"
    return text


def has_scale_warning(table: dict[str, Any]) -> bool:
    return any(NO_SCALE in str(warning) for warning in table.get("warnings") or [])


def split_long(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=limit, chunk_overlap=0, keep_separator="end",
        separators=["\n\n", "\n", ". ", "; ", ", ", " ", ""],
    )
    return [part.strip() for part in splitter.split_text(text) if part.strip()]


def close_headings(headings: list[str], line: str) -> list[str]:
    """« Total trading assets » ferme l'intertitre « Trading assets: » et ceux qu'il contient."""
    def key(text: str) -> str:
        return re.sub(r"\(\w{1,2}\)|[^\w\s]", "", text).lower().strip()

    label = key(line.split(" | ")[0])
    if label.startswith("total ") and " – " not in line.split(" | ")[0]:
        for i in range(len(headings) - 1, -1, -1):
            if key(headings[i]) and label.removeprefix("total ").startswith(key(headings[i])):
                return headings[:i]
    return headings


def table_parts(table: dict[str, Any], notes: list[str], limit: int, caption: str = "") -> list[str]:
    names, captions, lines = table_lines(table)
    title = squeeze(table.get("title"))[: limit // 4]
    captions = [text for text in dict.fromkeys([caption, *captions])
                if re.sub(r"\W*\bcontinued\b\W*$|\(\w\)$", "", text, flags=re.I).lower() not in title.lower()]
    around = [title, names or "", *captions, *(line for line, _ in lines), *notes]
    checked = mark_units(lines) if (table.get("scale_hint") or 1) > 1 and not explains_units(around) else lines
    marked, lines = checked != lines, checked
    top = "\n".join(line for line in (title, " ".join(captions)[: limit // 4], scale_line(table, names, marked)) if line)
    columns = f"Columns: {names}" if names else ""
    parts: list[list[str]] = []
    openings: list[int] = []       # nombre de lignes répétées au début de chaque partie
    headings: list[str] = []       # intertitres encore ouverts
    size = limit

    def write(text: str, opening: list[str], room: int = limit) -> None:
        nonlocal size
        if size + len(text) + 1 > room:
            carried: list[str] = []
            # Un intertitre reste avec les lignes qu'il annonce.
            while parts and headings and len(parts[-1]) - 1 > openings[-1] and parts[-1][-1] in headings:
                carried.insert(0, parts[-1].pop())
            above = [text for text in headings if text not in carried][-3:] if parts else []
            start = [line for line in opening if line]
            if above and columns in start:
                start.append(f"Row headings above: {' / '.join(above)}")
            parts.append(start + carried)
            openings.append(len(start))
            size = sum(len(line) + 1 for line in parts[-1])
        parts[-1].append(text)
        size += len(text) + 1

    # Des colonnes très longues sont écrites en entier une fois, puis raccourcies dans les répétitions.
    if len(columns) > limit // 2:
        for piece in split_long(columns, limit // 3):
            write(piece, [top])
        columns = columns[: limit // 3].rstrip() + "…"
    for line, kind in lines:
        if kind == "columns":
            for piece in split_long(line, limit // 2):
                write(piece, [top])
            columns = line if len(line) <= limit // 2 else line[: limit // 3].rstrip() + "…"
            headings = []
            continue
        headings = close_headings(headings, line)
        for piece in split_long(line, limit // 3):
            write(piece, [top, columns])
        if kind == "heading":
            headings = [*headings, line]
    columns = "Footnotes of this table:"
    headings = []
    for note in notes:          # une suite qui ne contient que des notes n'a pas besoin des colonnes
        for piece in split_long(note, limit // 3):
            write(piece, [title, columns], limit + limit // 6)
    return ["\n".join(part) for part in parts]


def prose_from_table(table: dict[str, Any]) -> str | None:
    """Certains tableaux « ambigus » sont du texte mis en colonnes, comme des définitions."""
    lines = []
    for row in table["rows"]:
        cells = [text for _, text in visible_cells(row) if not BULLET.match(text)]
        if cells:
            lines.append(": ".join(cells) if len(cells) == 2 and len(cells[0]) > 2 else " ".join(cells))
    longest = max((len(text) for row in table["rows"] for _, text in visible_cells(row)), default=0)
    return "\n".join(lines) if longest >= 60 else None


def ambiguous_reason(table: dict[str, Any]) -> str | None:
    """Un tableau « ambigu » est gardé, sauf s'il ne contient vraiment rien à chercher."""
    rows = [cells for row in table["rows"] if (cells := visible_cells(row))]
    texts = [text for cells in rows for _, text in cells]
    if any(CHECKBOX.search(text) for text in texts):
        return "cases à cocher"
    if sum("@" in text for text in texts) and len(rows) <= 8:
        return "contacts"
    if len(rows) < 2 or len(rows) <= 4 and max(len(cells) for cells in rows) < 2:
        return TITLE_ONLY
    return None


def without_scale(table: dict[str, Any]) -> dict[str, Any]:
    """Une liste, comme celle des filiales. Sa première ligne nomme les colonnes si sa première case est vide.

    La suite n'est jamais de l'en-tête : la première filiale ne doit pas devenir un nom de colonne.
    """
    table = {**table, "scale_hint": None, "unit_hint": None, "warnings": []}
    rows = [i for i, row in enumerate(table["rows"]) if visible_cells(row)]
    if rows[0] in (table.get("header_rows") or []) or visible_cells(table["rows"][rows[0]])[0][0] > 0:
        first = table["rows"][rows[0]]
        table["header_rows"] = [rows[0]]
        table["header_paths"] = [[squeeze(cell["text"])] if cell and squeeze(cell["text"]) else [] for cell in first]
    return table


# --- document entier -----------------------------------------------------------------------


def short_section(section: str | None, limit: int = 160) -> str:
    """Les deux derniers niveaux suffisent : « Item 7 … > Liquidity »."""
    parts = [squeeze(part) for part in (section or "").split(" > ")]
    parts = [part for text in parts if (part := CONTENTS_PREFIX.sub("", text))]
    if len(parts) > 2:
        parts = [parts[0], parts[-1]]
    text = " > ".join(parts)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class DocumentChunker:
    def __init__(self, filing: FilingInfo, document: DocumentInput, settings: ChunkingSettings) -> None:
        self.filing, self.document, self.settings = filing, document, settings
        self.result = Result()
        self.paragraphs: list[tuple[str, bool, str]] = []     # texte, intertitre ?, xpath
        self.section: str | None = None
        self.seen: Counter[str] = Counter()

    def exclude(self, reason: str, text: str) -> None:
        self.result.excluded.append(Excluded(reason, squeeze(text)[:200]))

    def add(self, kind: str, content: str, section: str | None, xpath: str,
            title: str | None = None, **extra: Any) -> None:
        filing, document = self.filing, self.document
        context = " | ".join(part for part in (
            filing.label, filing.form_type, filing.period, short_section(section)) if part)
        position = len(self.result.chunks)
        # L'identifiant dépend du contenu : si une règle change, les chunks identiques gardent leur vecteur.
        fingerprint = hashlib.sha256(f"{context}\n{content}".encode()).hexdigest()
        self.seen[fingerprint] += 1
        name, ticker = display(filing.cik, filing.company, filing.ticker)
        self.result.chunks.append(Chunk(
            id=str(uuid5(CHUNK_NAMESPACE, f"{document.document_id}/{fingerprint}/{self.seen[fingerprint]}")),
            document_id=document.document_id, position=position, kind=kind, section=section, title=title,
            context=context, content=content,
            metadata={
                "company": name, "ticker": ticker, "cik": filing.cik, "form_type": filing.form_type,
                "fiscal_year": filing.fiscal_year, "fiscal_period": filing.fiscal_period,
                "filing_date": filing.filing_date, "report_date": filing.report_date,
                "accession": filing.accession, "document_role": document.role, "filename": document.filename,
                "url": document.url, "xpath": xpath, "processing_version": "v1.4", **extra,
            },
        ))

    def flush(self) -> None:
        """Transforme les paragraphes en attente en chunks de texte."""
        limit = self.settings.text_max
        pieces = [(part, heading, xpath) for text, heading, xpath in self.paragraphs for part in split_long(text, limit)]
        self.paragraphs = []
        current: list[tuple[str, bool, str]] = []
        for piece in pieces:
            if current and sum(len(text) + 1 for text, _, _ in current) + len(piece[0]) > limit:
                carried = []
                while len(current) > 1 and current[-1][1]:     # un intertitre reste avec le texte qu'il annonce
                    carried.insert(0, current.pop())
                self.add_text(current)
                current = carried
            current.append(piece)
        if current:
            self.add_text(current)

    def add_text(self, pieces: list[tuple[str, bool, str]]) -> None:
        content = "\n".join(text for text, _, _ in pieces)
        if len(content) < self.settings.min_chars or all(heading for _, heading, _ in pieces):
            self.exclude("trop court ou titre seul", content)
        else:
            self.add("text", content, self.section, pieces[0][2])

    def scale_caption(self) -> str:
        """« (In millions, except per-share amounts) », écrit juste au-dessus d'un tableau, doit rester avec lui."""
        for i in range(len(self.paragraphs) - 1, max(-1, len(self.paragraphs) - 4), -1):
            text = self.paragraphs[i][0]
            if text.startswith("(") and len(text) <= 250 and SCALE_NOTE.search(text):
                del self.paragraphs[i]
                return text
        return ""

    def add_table(self, table: dict[str, Any], notes: list[str], xpath: str, caption: str = "") -> None:
        parts = table_parts(table, notes, self.settings.table_max, caption)
        warnings = list(table.get("warnings") or [])
        for number, content in enumerate(parts, 1):
            self.add("table", content, table.get("section"), xpath, squeeze(table.get("title")) or None,
                     table_id=table["table_id"], part=number, parts=len(parts), scale=table.get("scale_hint"),
                     unit=table.get("unit_hint"), warnings=warnings, scale_missing=has_scale_warning(table))

    def run(self) -> Result:
        blocks, tables = self.document.blocks, self.document.tables
        noise = noise_blocks(blocks)
        footers = {squeeze(blocks[i]["text"]) for i, reason in noise.items() if reason == "pied de page"}
        for i, reason in noise.items():
            self.exclude(reason, blocks[i]["text"])
        used: set[int] = set()
        bullet = ""
        for i, block in enumerate(blocks):
            if i in noise or i in used or block["type"] == "image":
                continue
            section = block.get("section")
            if SIGNATURES.search(section or ""):
                self.exclude("signatures", block.get("text") or "tableau de signatures")
                continue
            if section != self.section:
                self.flush()
                self.section, bullet = section, ""
            if block["type"] == "table":
                table = tables.get(block.get("table_id") or "")
                if table:
                    table = clean_table(table)
                if table and squeeze(table.get("title")) in footers:
                    table = {**table, "title": None}      # un pied de page n'est pas un titre
                if table is None:
                    self.exclude("tableau introuvable dans Postgres", block.get("table_id") or "")
                    continue
                preview = " / ".join(text for row in table["rows"][:6] for _, text in visible_cells(row))
                if table["classification"] == "layout":
                    self.exclude("tableau de mise en page", preview)
                elif is_toc_table(table):
                    self.exclude("sommaire", preview)
                elif table["classification"] == "data":
                    caption = self.scale_caption()
                    self.drop_announcement(table)
                    if sum(len(text) for text, _, _ in self.paragraphs) >= self.settings.text_max // 2:
                        self.flush()
                    self.add_table(table, self.footnotes(i, noise, used), block["xpath"], caption)
                elif prose := prose_from_table(table):
                    self.paragraphs.append((prose, False, block["xpath"]))
                elif reason := ambiguous_reason(table):
                    title = " ".join(text for row in table["rows"] for _, text in visible_cells(row))
                    if reason != TITLE_ONLY or len(title) > 160 or title.lower() in squeeze(section).lower():
                        self.exclude(reason, preview)
                    else:                    # « Canada / Other Americas » annonce le texte qui suit
                        self.paragraphs.append((title, True, block["xpath"]))
                else:
                    if sum(len(text) for text, _, _ in self.paragraphs) >= self.settings.text_max // 2:
                        self.flush()
                    self.add_table(without_scale(table), self.footnotes(i, noise, used), block["xpath"])
                continue
            text = squeeze(block.get("text"))
            if BULLET.match(text):
                bullet = "• "
                continue
            if text:
                heading = block["type"] == "heading" or (len(text) <= 100 and not bullet and text[-1] not in ".;:,!?")
                self.paragraphs.append((bullet + text, heading, block["xpath"]))
                bullet = ""
        self.flush()
        self.add_images()
        return self.result

    def drop_announcement(self, table: dict[str, Any]) -> None:
        """« The following table presents… » est déjà le titre du tableau : inutile de le garder deux fois."""
        title = squeeze(table.get("title")).lower()
        if self.paragraphs and title:
            text, heading, xpath = self.paragraphs[-1]
            if text.lower() in title:
                self.paragraphs.pop()
            elif title[-1] in ".:" and text.lower().startswith(title):
                self.paragraphs[-1] = (text[len(title):].strip(" :"), heading, xpath)     # la suite n'est pas dans le titre

    def footnotes(self, index: int, noise: dict[int, str], used: set[int]) -> list[str]:
        """Les notes « (a) … » placées juste sous un tableau restent avec lui."""
        blocks, notes, i = self.document.blocks, [], index + 1
        while i < len(blocks):
            text = squeeze(blocks[i].get("text"))
            if blocks[i]["type"] == "table" or blocks[i].get("section") != blocks[index].get("section"):
                break
            if i not in noise and text:
                bare_mark = notes and re.fullmatch(r"\(\s*\w{1,2}\s*\)", notes[-1])
                if bare_mark:
                    notes[-1] += " " + text
                elif FOOTNOTE.match(text):
                    notes.append(text)
                else:
                    break
                used.add(i)
            i += 1
        return notes

    def add_images(self) -> None:
        for image in self.document.images:
            description = squeeze(image.get("description"))
            words = re.findall(r"[^\W\d_]{3,}", image.get("ocr") or "")
            readable = len(words) >= 12
            if not description and not readable:
                self.exclude("image sans description ni texte lisible", image.get("src") or "")
                continue
            parts = []
            if description:
                parts.append(f"Image description: {description}")
            if readable:
                parts.append(f"Text in the image: {squeeze(image['ocr'])}")
            for content in split_long("\n".join(parts), self.settings.text_max):
                self.add("image", content, image.get("section"), image.get("xpath") or "", image_id=image.get("image_id"),
                         image_type=image.get("image_type"), image_key=image.get("storage_key"))


def chunk_document(filing: FilingInfo, document: DocumentInput,
                   settings: ChunkingSettings | None = None) -> Result:
    return DocumentChunker(filing, document, settings or ChunkingSettings()).run()


def lost_numbers(document: DocumentInput, result: Result) -> list[str]:
    """Contrôle : les nombres des tableaux gardés qui ne sont écrits dans aucun de leurs chunks."""
    written: dict[str, set[str]] = {}
    for chunk in result.chunks:
        if chunk.kind == "table":
            written.setdefault(chunk.metadata["table_id"], set()).update(re.findall(r"\d[\d,.]*", chunk.content))
    return [f"{number} dans « {squeeze(table.get('title'))[:60]} » ({document.filename})"
            for table_id, numbers in written.items() if (table := document.tables.get(table_id))
            for row in table["rows"] for _, text in visible_cells(row)
            for number in re.findall(r"\d[\d,.]*", text) if number not in numbers]
