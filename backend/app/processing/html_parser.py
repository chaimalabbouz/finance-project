"""Parse SEC HTML without fetching resources or running browser scripts."""
from __future__ import annotations
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urldefrag, unquote
from lxml import etree, html
from .contracts import Block, Cell, ImageOccurrence, Link, ParsedDocument, Source, Table, digest

ITEM = re.compile(r"^\s*(?:part\s+[IVX]+[.\s:–-]+)?item\s+(\d{1,2}(?:\.\d{2}|[a-z])?)(?:[.\s:–—-]|$)", re.I)
PART = re.compile(r"^part\s+[IVX]+\.?$", re.I)
BLOCKS = {"p","li","div","section","article","blockquote","pre","h1","h2","h3","h4","h5","h6","table","img","ul","ol","dl","dt","dd","figure","figcaption","tr","td","th"}
SKIP = {"script","style","noscript","template","ix:header","ix:hidden","ix:references","ix:resources","head"}
NUM = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$|^[+-]?\.\d+$")

def clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\u00a0", " ")).strip()

def tag(el) -> str:
    return str(el.tag).lower() if isinstance(el.tag, str) else ""

def hidden(el) -> bool:
    style = el.get("style", "")
    return (not tag(el) or tag(el) in SKIP or el.get("hidden") is not None
            or bool(re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!important)?\s*(?:;|$)", style, re.I)))

def visible(el, *, skip_tables=False) -> str:
    if hidden(el) or (skip_tables and tag(el) == "table"):
        return ""
    out = [el.text or ""]
    for child in el:
        if tag(child) == "br":
            out.append(" ")
        else:
            out.append(visible(child, skip_tables=skip_tables))
        if tag(child) in BLOCKS:
            out.append(" ")
        out.append(child.tail or "")
    return "".join(out)

def numeric(raw: str):
    s = clean(raw).replace("−","-")
    if s.lower() in {"","—","–","-","n/a","na","nm","n/m","not applicable"}:
        return None, None
    # Renvoi de note collé au nombre : « 1,234(a) ».
    s = re.sub(r"(?<=[\d%)])\s*\((?:[a-z]|\d{1,2})\)$", "", s)
    s = re.sub(r"^\$\s*\((.*)\)$", r"($\1)", s)       # « $(1,234) »
    s = re.sub(r"^\((.*)\)\s*%$", r"(\1%)", s)          # « (5)% »
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1].strip()
    unit = None
    if s.endswith("%"):
        unit, s = "%", s[:-1].strip()
    if s.startswith("$"):
        unit, s = "USD?", s[1:].strip()
    if neg and s.startswith(("+","-")):
        return None, unit
    if not NUM.fullmatch(s):
        return None, unit
    try:
        value = Decimal(s.replace(",",""))
        return (-value if neg else value), unit
    except InvalidOperation:
        return None, unit

def local_name(url: str | None) -> str:
    return unquote(urlsplit(url or "").path.rsplit("/",1)[-1])

def resolve_link(href, text, xpath, source, registry, anchors, image=False):
    href = href.strip()
    if not href or href.startswith(("javascript:", "data:", "mailto:", "tel:")):
        return Link(href=href,text=text,xpath=xpath,kind="ignored")
    try:
        full = urljoin(source.url, href)
        base, frag = urldefrag(full)
        parsed = urlsplit(base)
        if parsed.scheme not in {"http","https"} or parsed.username or parsed.password:
            return Link(href=href,text=text,xpath=xpath,kind="ignored")
        target = registry.get(base)
        fragment = unquote(frag) or None
        if base == urldefrag(source.url)[0]:
            kind = "internal"
        elif target:
            kind = "local_image" if target.role == "images" else "local_document"
        elif parsed.scheme == "https" and parsed.hostname in {"www.sec.gov","sec.gov","data.sec.gov"}:
            kind = "missing_local" if base.startswith(source.url.rsplit("/",1)[0] + "/") else "sec_other"
        else:
            kind = "external"
        return Link(href=href,text=text,xpath=xpath,kind=kind,target_url=base,fragment=fragment,
                    target_document_id=target.document_id if target else (source.document_id if kind=="internal" else None),
                    target_xpath=anchors.get(fragment) if kind=="internal" else None)
    except ValueError:
        return Link(href=href,text=text,xpath=xpath,kind="ignored")

def span(el, name):
    try:
        n = int(el.get(name, "1"))
    except ValueError:
        n = 1
    if not 1 <= n <= 256:
        raise ValueError(f"Unsupported table {name}={n}; manual review required")
    return n

def ix_references(el):
    result = []
    for child in el.iter():
        if tag(child) in {"ix:nonfraction","ix:nonnumeric","ix:fraction"}:
            result.append({k:v for k,v in child.attrib.items() if k.lower() in
                           {"id","name","contextref","unitref","scale","sign","decimals","format"}})
    return result

def previous_text(el):
    for sibling in el.itersiblings(preceding=True):
        if tag(sibling) == "table":
            break
        t = clean(visible(sibling))
        if t:
            return t[:500]
    return ""

def next_text(el):
    for sibling in el.itersiblings():
        if tag(sibling) == "table":
            break
        t = clean(visible(sibling))
        if t:
            return t[:500]
    return ""

# --- Titres des tableaux -------------------------------------------------
# Un titre peut se trouver hors du bloc (div, ix:continuation...) qui contient
# le tableau : on remonte donc le document, ligne par ligne, depuis le tableau.
TITLE_MAX_LINES = 10         # lignes examinées au plus au-dessus du tableau
TITLE_MAX_PROSE = 4          # paragraphes ordinaires traversés au plus
RUNNING_HEADER_MIN = 8       # répétitions à partir desquelles un texte est un en-tête de page
MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
PAGE_NOISE = re.compile(r"^(?:(?:page\s+)?[-–—]?\s*(?:[a-z]{1,2}-)?\d{1,4}\s*[-–—]?|[ivxl]+|(?:back to\s+)?table of contents)$", re.I)
UNIT_LINE = re.compile(r"^(?:(?:amounts?|dollars?|u\.?s\.? dollars?|\$|usd|shares)\s+)*(?:in\s+)(?:thousands|millions|billions)\b.{0,120}$|^(?:un)?audited$", re.I)
PERIOD_LINE = re.compile(r"^(?:(?:as\s+of|as\s+at|at|for|the|and|or|to|through|ended|ending|fiscal|years?|quarters?|quarterly|periods?|months?|weeks?|"
                         r"three|six|nine|twelve|thirteen|twenty|thirty|fifty|two|" + MONTH + r"|\d{1,2}|(?:19|20)\d{2})[\s,.\-–—]*)+$", re.I)
FOOTNOTE = re.compile(r"^(?:\(\s*(?:\d{1,2}|[a-z])\s*\)|\*|†|see accompanying|the accompanying notes)", re.I)
TABLE_VERB = r"(?:presents?|provides?|shows?|summari[sz]es?|sets?|outlines?|reflects?|details?|includes?|lists?|describes?|disclose[sd]?)"
# Phrase qui annonce un tableau, et non une simple remarque sur ce tableau.
INTRO = re.compile(r":$|\bas follows\b|\bthe following (?:\w+\s+){0,3}(?:amounts?|expenses?|activity|shares|results)\b|^(?:the\s+)?following\b.*\btables?\b|^(?:the|this|these)\s+(?:\w+\s+)?tables?\b.*\b" + TABLE_VERB + r"\b|"
                   r"\b(?:presented|provided|shown|summari[sz]ed|included|reflected|set forth|outlined|detailed|disclosed)\s+in\s+the\s+(?:following\s+)?tables?\b", re.I)
REMARK = re.compile(r"\b(?:does|do|may|is|are|should) not\b|\btables?\s+(?:also\s+)?excludes?\b|\bexcluded from\b", re.I)
PLURAL_INTRO = re.compile(r"\b(?:following(?:\s+\w+)?\s+tables|(?:the|these)\s+tables)\b", re.I)
COMPANY = re.compile(r"(?:\b(?:inc|corp|corporation|co|company|companies|ltd|limited|plc|llc|n\.a)\.?|\band (?:its )?(?:consolidated )?subsidiaries)(?:\s*\(.*\))?$", re.I)
ADDRESS = re.compile(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")
CONTINUED = re.compile(r"\s*[,(–—-]*\s*\bcontinued\b(?:\s+from\s+previous\s+page)?\s*\)?\s*$", re.I)
LIST_MARK = re.compile(r"^[•●▪◦·○■]")

def has_block(el) -> bool:
    return any(tag(d) in BLOCKS for d in el.iterdescendants())

def lines_backwards(nodes, lead):
    """Lignes visibles d'une suite de nœuds, de la dernière à la première."""
    run = []
    def flush():
        line = clean("".join(reversed(run)))
        run.clear()
        return [("text", line)] if line else []
    for node in nodes:
        run.append(node.tail or "")
        if hidden(node):
            continue
        t = tag(node)
        if t == "br":
            yield from flush()
        elif t == "table":
            yield from flush()
            yield "table", node
        elif t in BLOCKS or has_block(node):
            yield from flush()
            if has_block(node):
                yield from lines_backwards(reversed(node), node.text)
            else:
                line = clean(visible(node))
                if line:
                    yield "text", line
        else:
            run.append(visible(node))
    run.append(lead or "")
    yield from flush()

def lines_before(el):
    """Remonte le document depuis el, en sortant des blocs qui l'enferment."""
    node = el
    while node is not None and tag(node) != "body":
        parent = node.getparent()
        yield from lines_backwards(node.itersiblings(preceding=True), parent.text if parent is not None else "")
        node = parent

def small_table_line(el):
    """Texte d'un petit tableau de mise en page (titre encadré), sinon None."""
    cells = []
    for node in el.iter("td", "th"):
        text = clean(visible(node, skip_tables=True))
        if text:
            cells.append(text)
        if len(cells) > 4:
            return None
    if sum(numeric(c)[0] is not None for c in cells) >= 2:
        return None
    line = " ".join(cells)
    return line if len(line) <= 200 else None

def running_headers(root) -> set[str]:
    """Textes courts répétés de page en page (nom de la société, « Table of Contents »...)."""
    counts = {}
    for el in root.iter():
        if tag(el) not in BLOCKS or tag(el) in {"img", "td", "th"} or hidden(el) or has_block(el):
            continue
        if next(el.iterancestors("table"), None) is not None:
            continue
        text = clean(visible(el))
        if text and len(text) <= 120 and not INTRO.search(text):
            counts[text.casefold()] = counts.get(text.casefold(), 0) + 1
    return {text for text, n in counts.items() if n >= RUNNING_HEADER_MIN}

def sentences(text: str) -> list[str]:
    # Une phrase finit par un point suivi d'une majuscule ; « U.S. » et « Inc. » ne coupent pas.
    return re.split(r"(?<=[a-z0-9)%]{2}[.;])(?<!\bInc\.)(?<!\bCorp\.)(?<!\bNo\.)\s+(?=[A-Z])", text)

def tidy_title(text: str) -> str:
    """Retire « (continued) » et les renvois de note, comme « (a) », en fin de titre."""
    return re.sub(r"(?:\s*\([a-z]\))+$", "", CONTINUED.sub("", text)).strip()

def unit_or_period(line: str) -> bool:
    outside = clean(re.sub(r"\([^()]*\)", " ", line)).strip("() ")
    return not outside or bool(UNIT_LINE.match(outside) or UNIT_LINE.match(line.strip("() ")) or PERIOD_LINE.match(outside))

def row_texts(el, limit=4) -> list[list[str]]:
    """Textes des premières lignes non vides."""
    rows = []
    for row in el.iter("tr"):
        cells = [clean(visible(c, skip_tables=True)) for c in row if tag(c) in {"td", "th"}]
        cells = [c for c in cells if c]
        if cells:
            rows.append(cells)
        if len(rows) == limit:
            break
    return rows

def row_key(cells: list[str]) -> str:
    """Ligne d'en-tête sans dates ni unités, pour reconnaître la suite d'un tableau."""
    text = re.sub(r"\([^()]*\)", " ", " ".join(cells))
    text = re.sub(r"\b(?:three|six|nine|twelve|months?|years?|quarters?|ended|as of|" + MONTH + r")\b|\d+", " ", text, flags=re.I)
    return re.sub(r"[^a-z]+", " ", text.casefold()).strip()

def continues(el, previous, direct: bool) -> bool:
    """Vrai si el est la suite du tableau précédent (coupé par un saut de page)."""
    mine, theirs = row_texts(el), row_texts(previous)
    if not mine or not theirs:
        return False
    if direct and (mine[0] == theirs[0] or sum(numeric(c)[0] is not None and not YEAR.fullmatch(c) for c in mine[0][1:]) >= 1):
        return True                 # mêmes en-têtes, ou aucune ligne d'en-tête
    key = next((k for k in map(row_key, mine) if len(k) >= 12), None)
    return key is not None and key in {row_key(r) for r in theirs}

def inner_title(rows) -> tuple[str | None, bool]:
    """Titre écrit dans le tableau : lignes à cellule unique, avant les en-têtes de colonnes.

    Le booléen signale un « (continued from previous page) » sans titre.
    """
    texts = [[c for c in row if c and c.text and not c.covered] for row in rows[:12]]
    texts = [cells for cells in texts if cells]
    first = min((cells[0].col for cells in texts), default=0)
    found, company, continued = [], None, False
    for cells in texts:
        line = cells[0].text
        if len(cells) > 1 or cells[0].col != first:
            # Une ligne de valeurs juste après : c'était un libellé de rubrique, pas un titre.
            if any(c.numeric_value is not None and not YEAR.fullmatch(c.text) for c in cells[1:]):
                return None, continued
            break
        if unit_or_period(line):
            if CONTINUED.search(line):
                continued = True
            continue
        if len(line) > 200 or line.endswith(":") or not re.search(r"[A-Za-z]{3}", line) or FOOTNOTE.match(line) or LIST_MARK.match(line):
            break
        if COMPANY.search(line):
            company = company or line
        elif len(found) < 3:
            found.append(tidy_title(line))
    else:
        return None, continued      # aucune ligne à plusieurs cellules : pas un vrai tableau
    return " – ".join(found) or company, continued

def title_before(el, repeated: set[str], titles: dict, near: dict) -> tuple[str | None, bool, int]:
    """Titre fiable le plus proche au-dessus du tableau, s'il s'agit d'une phrase,
    et le nombre de paragraphes qui l'en séparent."""
    seen = prose = 0
    footnotes = False
    for kind, value in lines_before(el):
        if kind == "table":
            previous, value = value, small_table_line(value)
            if value is None:
                # Autre tableau de données : son titre n'est le nôtre que si celui-ci est sa
                # suite, ou si la phrase annonçait plusieurs tableaux (« The following tables »).
                title, announced = titles.get(previous, (None, None))
                if not seen and announced and PLURAL_INTRO.search(announced):
                    return announced, True, prose
                if not seen and title and continues(el, previous, not footnotes):
                    near["previous"] = previous
                    return title, True, prose
                return None, False, prose
            if not value:           # tableau vide, simple espacement
                continue
        line = value
        item = ITEM.match(line)
        if PART.match(line) or item and not line[item.end():].strip():
            continue                # « PART II », « Item 8 » seuls : haut de page
        if PAGE_NOISE.match(line) or line.casefold() in repeated or not re.search(r"[A-Za-z]{2}", line):
            continue
        if FOOTNOTE.match(line):
            announced = [s for s in sentences(FOOTNOTE.sub("", line).strip()) if INTRO.search(s) and not s.endswith(":")]
            if announced and not seen and not footnotes and not REMARK.search(announced[-1]):
                return announced[-1], True, prose
            footnotes = True        # notes du tableau précédent
            continue
        if footnotes:
            return None, False, prose
        if ADDRESS.search(line):
            return None, False, prose   # fin de lettre signée
        if unit_or_period(line):
            near.setdefault("lines", []).append(line)
            continue
        if COMPANY.search(line) and len(line) <= 120:
            continue
        seen += 1
        if seen > TITLE_MAX_LINES or item:
            return None, False, prose      # un titre « Item » est déjà enregistré dans « section »
        if not LIST_MARK.match(line):
            announced = [s for s in sentences(line) if INTRO.search(s) and not REMARK.search(s) and not re.match(r"in the\b", s, re.I)]
            if announced and len(announced[-1]) <= 500:
                return announced[-1], True, prose
            if len(line) <= 180 and re.match(r"[^a-z]*[A-Z0-9]", line) and not re.match(r"[a-z]", line) and (not re.search(r"[.;,]$", line) or re.match(r"note\s+\d", line, re.I)):
                return tidy_title(line), False, prose
        prose += 1
        if prose > TITLE_MAX_PROSE:
            return None, False, prose
    return None, False, prose

def table_title(el, rows, caption: str, repeated: set[str], titles: dict, near: dict) -> str | None:
    """Titre du tableau ; titles garde (titre, phrase d'annonce) des tableaux déjà lus."""
    above, is_sentence, distance = title_before(el, repeated, titles, near)
    if is_sentence and "previous" not in near:
        near.setdefault("lines", []).append(above)
    inner, continued = inner_title(rows)
    title = caption or inner or above
    if continued and not inner and not above:
        previous = next((v for kind, v in lines_before(el) if kind == "table" and titles.get(v, (None,))[0]), None)
        title = title or titles.get(previous, (None,))[0]
    elif inner and not caption and above and not is_sentence and len(above) <= 100 and distance <= 1:
        # Un intertitre précise de quoi parle « Selected metrics » ; une phrase n'ajoute rien.
        if above.casefold() not in inner.casefold() and inner.casefold() not in above.casefold():
            title = f"{above} – {inner}"
    titles[el] = (title, above if is_sentence else None)
    return title

# --- Échelle et unité ------------------------------------------------------
SCALES = {"thousand": 10**3, "million": 10**6, "billion": 10**9, "000": 10**3}
SCALE_TEXT = re.compile(r"\bin\s+(?:u\.?s\.?\s+)?(?:\$\s*|dollars?\s+)?(thousand|million|billion)s\b|"
                        r"\b(thousand|million|billion)s\s+of\s+(?:u\.?s\.?\s+)?dollars\b|\(\s*(?:in\s+)?\$?\s*(000)['’]?s?\b", re.I)
EXCEPTION = re.compile(r"\b(?:except|unless|other than)\b[^()]*", re.I)
YEAR = re.compile(r"(?:19|20)\d{2}(?:\s*\([a-z0-9]{1,2}\))?")   # « 2021 » ou « 2021(a) »

def text_scale(text: str) -> int | None:
    """Première échelle écrite, « in millions » par exemple."""
    m = SCALE_TEXT.search(text)
    return SCALES[next(g for g in m.groups() if g).lower()] if m else None

def xbrl_scale(cells) -> tuple[int | None, bool]:
    """Échelle des montants en dollars déclarée par XBRL, et présence de tels montants."""
    counts = {}
    for cell in cells:
        for ref in cell.ix_references:
            unit = (ref.get("unitref") or "").casefold()
            if "usd" in unit and "share" not in unit and "shr" not in unit:
                try:
                    power = int(ref.get("scale") or 0)
                except ValueError:
                    continue
                counts[power] = counts.get(power, 0) + 1
    if not counts:
        return None, False
    power, n = max(counts.items(), key=lambda item: item[1])
    clear = n >= 2 and n / sum(counts.values()) >= 0.6
    return (10**power if clear and power in {3, 6, 9} else None), True

def table_scale(rows, near: dict, known: dict) -> tuple[int | None, str | None, list[str]]:
    """Échelle et devise du tableau, avec les réserves à connaître avant de multiplier.

    known garde (échelle, devise) des tableaux déjà lus, pour leurs suites.
    """
    lines = [[c for c in row if c and c.text and not c.covered] for row in rows]
    lines = [cells for cells in lines if cells]
    cells = [c for line in lines for c in line]
    first = min((c.col for c in cells), default=0)
    body = next((i for i, line in enumerate(lines) if any(
        c.numeric_value is not None and c.col != first and not YEAR.fullmatch(c.text) for c in line)), len(lines))
    warnings, scale, source, columns = [], None, "", []
    for i, line in enumerate(lines):
        for cell in line:
            found = text_scale(cell.text)
            if not found:
                continue
            if i < body and (cell.col == first or len(line) == 1 and cell.colspan > 1):
                if scale is None:
                    scale, source = found, cell.text
                    continue
            elif cell.col != first:
                columns.append(cell.text)
                continue
            if scale is not None and found != scale:
                warnings.append(f"autre échelle pour une ligne : {cell.text[:150]}")
    if scale is None and not columns:
        source = next((t for t in near.get("lines", []) if text_scale(t)), "")
        scale = text_scale(source)
    official, dollars = xbrl_scale(cells)
    if official and scale and official != scale:
        warnings.append(f"échelle du texte ({scale}) différente de XBRL ({official}), XBRL retenu")
    scale = official or scale
    if columns:
        warnings.append(f"échelle propre à une colonne : {'; '.join(dict.fromkeys(columns))[:200]}")
    exception = EXCEPTION.search(source)
    if exception:
        warnings.append(f"échelle non applicable partout : {exception.group(0).strip()}")
    old_scale, old_unit = known.get(near.get("previous"), (None, None))
    text = " ".join([*(c.text for line in lines[:body] for c in line), *near.get("lines", [])])
    if dollars or re.search(r"\bUSD\b|U\.S\. dollars|\bdollars\b", text, re.I):
        unit = "USD"
    elif any(c.unit_hint == "USD?" or c.text == "$" for c in cells):
        unit = "USD?"               # signe « $ » seul : dollar probable, non confirmé
    else:
        unit = None
    if scale is None and not columns:
        scale = old_scale
    if scale is None and not columns and unit and not dollars:
        warnings.append("montants sans échelle écrite : ne pas supposer des dollars entiers")
    return scale, unit or old_unit, warnings

# --- Lignes d'en-tête ------------------------------------------------------
HEADER_MAX_ROWS = 6
PLACEHOLDER = {"—", "–", "-", "n/a", "na", "nm", "n/m", "*"}

def is_bold(node) -> bool:
    """Vrai si tout le texte de la cellule est en gras."""
    text = clean(visible(node, skip_tables=True))
    if not text:
        return False
    for el in node.iter():
        if tag(el) in {"b", "strong"} or re.search(r"font-weight\s*:\s*(?:bold|[6-9]00)", el.get("style", ""), re.I):
            if clean(visible(el, skip_tables=True)) == text:
                return True
    return False

def is_value(cell) -> bool:
    """Donnée du tableau : montant, taux, intervalle ou tiret, mais pas une année d'en-tête."""
    if any(ref.get("unitref") for ref in cell.ix_references) or cell.text.casefold() in PLACEHOLDER:
        return True
    if YEAR.fullmatch(cell.text):
        return False
    return cell.numeric_value is not None or bool(re.fullmatch(r"[$(]*\s*\d[\d.,%$\s()–-]*", cell.text))

def infer_headers(rows, bold: set) -> tuple[list[int], list[int]]:
    """Lignes d'en-tête du haut, puis en-têtes répétés plus bas dans le tableau."""
    lines = [(i, [c for c in row if c and c.text and not c.covered]) for i, row in enumerate(rows)]
    lines = [(i, cells) for i, cells in lines if cells]
    if not lines:
        return [], []
    width = len(rows[0])
    first = min(cells[0].col for _, cells in lines)
    top, body = [], None
    named = False                   # une ligne d'en-tête complète, libellé compris, a été lue
    for n, (i, cells) in enumerate(lines):
        others = [c for c in cells if c.col != first]
        if any(is_value(c) for c in others):
            body = n
            break
        if not others:
            if top and not unit_or_period(cells[0].text):
                body = n            # première rubrique, « Assets » par exemple
                break
            # Date commune à toutes les colonnes.
            if unit_or_period(cells[0].text) and cells[0].colspan * 2 >= width and re.search(r"\d{4}|ended", cells[0].text, re.I):
                top.append(i)
            continue
        label = cells[0].text
        plain = cells[0].col == first and not text_scale(label) and (not unit_or_period(label) or not re.search(r"[A-Za-z]", label))
        if len(top) == HEADER_MAX_ROWS or plain and named and not all(unit_or_period(c.text) for c in others):
            body = n                # « Exhibit Number | Description » est passé : ligne de données
            break
        named = named or plain
        top.append(i)
    if body is None:
        # Tableau de texte : seules les premières lignes en gras sont des en-têtes.
        kept = []
        for i in top:
            if not all((i, c.col) in bold for c in rows[i] if c and c.text and not c.covered):
                break
            kept.append(i)
            line = [c for c in rows[i] if c and c.text and not c.covered]
            if len(line) > 1 and line[0].col == first:
                break               # ligne complète : les suivantes sont des données
        return (kept if len(kept) < len(lines) else []), []
    if not top:
        return [], []
    keys = {row_key([c.text for c in rows[i] if c and c.text and not c.covered]) for i in top}
    again = []
    for i, cells in lines[body:]:
        others = [c for c in cells if c.col != first]
        if not others or any(is_value(c) for c in others):
            continue
        key = row_key([c.text for c in cells])
        if all(unit_or_period(c.text) for c in others) or len(key) >= 12 and key in keys:
            again.append(i)
    return top, again

# --- Valeurs des cellules --------------------------------------------------
OPEN_NEGATIVE = re.compile(r"^\$?\s*\(\s*\$?\s*([\d.,]+)$")

def drop_blank_rows(rows):
    """Retire les lignes de mise en page, sans aucun texte, et renumérote les cellules."""
    kept = [i for i, row in enumerate(rows) if any(c and (c.text or c.ix_references) for c in row)]
    if not kept or len(kept) == len(rows):
        return rows
    result = [rows[i] for i in kept]
    for new, old in enumerate(kept):
        for cell in filter(None, rows[old]):
            cell.rowspan = max(1, sum(cell.row <= k < cell.row + cell.rowspan for k in kept)) if cell.rowspan > 1 else 1
    for new, old in enumerate(kept):
        for cell in filter(None, rows[old]):
            cell.row = new
    return result

def read_split_values(rows):
    """Relit les valeurs dont le signe ou l'unité se trouve dans la cellule voisine."""
    for row in rows:
        cells = [c for c in row if c and c.text and not c.covered]
        for k, cell in enumerate(cells):
            before = cells[k - 1].text if k else ""
            after = cells[k + 1].text if k + 1 < len(cells) else ""
            m = OPEN_NEGATIVE.match(cell.text)
            if m and re.match(r"\)", after):              # « (1,234 » puis « ) »
                value, _ = numeric(m.group(1))
                cell.numeric_value = -value if value is not None else None
            if cell.numeric_value is None:
                # Un tiret déclaré comme montant dans XBRL vaut zéro.
                if cell.text in {"—", "–", "-"} and any(ref.get("unitref") and "zero" in (ref.get("format") or "").replace("dash", "zero").lower()
                                                         for ref in cell.ix_references):
                    cell.numeric_value = Decimal(0)
                else:
                    continue
            if re.match(r"\)?\s*%", after):
                cell.unit_hint = "%"
            elif before == "$" and not cell.unit_hint:
                cell.unit_hint = "USD?"

def clear_labels(rows, headers: list[int]):
    """Une année d'en-tête ou de libellé, ou un renvoi « (1) », n'est pas un montant."""
    cells = [c for row in rows for c in row if c and c.text and not c.covered]
    first = min((c.col for c in cells), default=0)
    commas = any(re.search(r"\d,\d{3}", c.text) for c in cells)
    for cell in cells:
        if cell.numeric_value is None or any(ref.get("unitref") for ref in cell.ix_references):
            continue
        year = YEAR.fullmatch(cell.text)
        if cell.row in headers or cell.col == first and (year or re.fullmatch(r"\(\d{1,2}\)", cell.text)):
            cell.numeric_value = None
        elif year and commas and cell.unit_hint is None:
            cell.numeric_value = None   # ailleurs, les milliers ont une virgule : c'est une année

# --- Sections --------------------------------------------------------------
# Une section s'écrit « ITEM 8. FINANCIAL STATEMENTS > NOTE 4 — INVESTMENTS » :
# d'abord le chapitre officiel, puis l'entrée du sommaire et l'intertitre s'ils existent.
SECTION_SEP = " > "
NOTE_HEADING = re.compile(r"^note\s+\d+[a-z]?\s*[-–—.:]\s*\S", re.I)
PART_START = re.compile(r"^part\s+[IVX]+\b", re.I)
TOC_MIN_ROWS = 5
TOC_GAP = 150                # caractères au plus entre deux entrées d'un sommaire sans liens

def item_of(text: str) -> tuple[str, str] | None:
    """(numéro, titre) d'un intitulé « Item 7A. Market risk », sinon None."""
    m = ITEM.match(text)
    if not m or len(text) > 250:
        return None
    title = text[m.end():].strip(" .:–—-")
    if re.match(r"[a-z,;)]", title):    # « Item 7 of this report » : une phrase
        return None
    return m.group(1).upper(), title

def toc_entries(root, position: dict, anchors: dict) -> list[tuple[int, str | None, str | None]]:
    """Entrées du sommaire à liens : (position de la cible, chapitre, sous-chapitre)."""
    links = []
    for a in root.iter("a"):
        href = (a.get("href") or "").strip()
        target = anchors.get(unquote(href[1:])) if href.startswith("#") else None
        if target is not None and position[target] > position[a] and not any(hidden(x) for x in [a, *a.iterancestors()]):
            links.append((a, position[target]))
    if not links:
        return []
    start = min(target for _, target in links)
    rows = {}
    for a, target in links:
        if position[a] < start:         # le sommaire précède tout ce qu'il annonce
            row = next((x for x in a.iterancestors() if tag(x) == "tr"), None)
            row = row if row is not None else next((x for x in a.iterancestors() if tag(x) in BLOCKS), a)
            rows.setdefault(row, target)
    if len(rows) < TOC_MIN_ROWS:
        return []
    entries, item = [], None
    for row, target in rows.items():
        cells = [c for c in row if tag(c) in {"td", "th"}] if tag(row) == "tr" else [row]
        texts = [t for t in (clean(visible(c)) for c in cells) if t and not re.fullmatch(r"[\d\s,–-]+", t)]
        name = re.sub(r"[\s.]+\d{1,3}$", "", " ".join(texts)).strip()
        if not name or PART_START.match(name) and not item_of(name):
            continue
        if item_of(name):
            item = name
            entries.append((target, item, None))
        elif re.match(r"signatures?\b", name, re.I):
            item = None
            entries.append((target, name, None))
        else:
            entries.append((target, item, name.rstrip(":")))
    return entries

def unlinked_toc(items: list[tuple[int, str, str]], texts: list[str]) -> set[int]:
    """Blocs d'un sommaire sans liens : intitulés serrés, répétés plus loin dans le document."""
    skipped, group = set(), []
    def close():
        if len(group) >= 3:
            later = {number for k, number, _ in items if k > group[-1][0]}
            if sum(number in later for _, number, _ in group) * 2 > len(group):
                skipped.update(k for k, _, _ in group)
    for entry in items:
        if group and sum(len(t) for t in texts[group[-1][0] + 1:entry[0]]) > TOC_GAP:
            close()
            group = []
        group.append(entry)
    close()
    return skipped

def is_subheading(text: str, repeated: set[str]) -> bool:
    if len(text) > 160 or text.casefold() in repeated or ITEM.match(text) or PART_START.match(text):
        return False
    if NOTE_HEADING.match(text):
        return not text.endswith(".") or len(text) < 80
    letters = re.sub(r"[^A-Za-z]", "", text)
    return (len(letters) >= 6 and text == text.upper() and not re.search(r"[.;,:]$|/S/|\d{4}", text)
            and not COMPANY.search(text) and not PAGE_NOISE.match(text) and not ADDRESS.search(text)
            and not LIST_MARK.match(text) and not re.search(r"\bLLP\b", text))

def join_section(*parts) -> str | None:
    result = []
    for part in parts:
        if part and not any(part.casefold().strip(" .") in p.casefold() for p in result):
            result.append(part)
    return SECTION_SEP.join(result) or None

def locate_sections(blocks, origins, position, entries, repeated, small_tables) -> list[str | None]:
    """Section de chaque bloc, dans l'ordre du document."""
    texts = [small_tables.get(b.table_id, "") if b.type == "table" else b.text for b in blocks]
    items = [(k, *found) for k, text in enumerate(texts) if (found := item_of(text)) and not re.search(r"\s\d{1,3}$", text)]
    in_toc = unlinked_toc(items, texts)
    first_target = min((t for t, _, _ in entries), default=0)
    headings = {k: (number, title) for k, number, title in items
                if k not in in_toc and not (entries and position[origins[k]] < first_target)}
    queue = sorted(entries, key=lambda e: e[0])
    chapter = entry = sub = number = None
    seen, result, chapters = set(), [], []
    for k, (block, text) in enumerate(zip(blocks, texts)):
        here = position[origins[k]]
        while queue and queue[0][0] <= here:
            _, item, name = queue.pop(0)
            found = item_of(item or "")
            if not item or not found or found[0] != number:
                chapter, number = item, found[0] if found else None
            entry, sub = name, None
        if k in headings:
            new, title = headings[k]
            full = text
            if not title:
                # « Item 7 » seul : le titre suit souvent dans un des blocs voisins.
                near = [j for j in range(k + 1, min(k + 4, len(blocks))) if texts[j]]
                same = next((texts[j] for j in near if j in headings and headings[j][0] == new and headings[j][1]), None)
                after = texts[near[0]] if near else ""
                if same:
                    full = same
                elif new != number and after and len(after) <= 150 and re.match(r"[A-Z]", after) and not re.search(r"[.;,:]$", after) \
                        and not item_of(after) and not PART_START.match(after) and blocks[near[0]].type != "table":
                    full = f"{text.rstrip('.')}. {after}"
            key = (new, full.casefold())
            if full != text or title or new != number:
                if new != number or (title or full != text) and chapter != full and key not in seen:
                    if new != number:
                        entry = None
                    chapter, number, sub = full, new, None
                    seen.add(key)
        elif text and is_subheading(text, repeated):
            sub = text
        result.append(join_section(chapter, entry, sub))
        chapters.append(chapter or entry)
    if any(chapters):
        # Avant le premier chapitre : page de garde et sommaire, sans section.
        first = next(k for k, name in enumerate(chapters) if name)
        result[:first] = [None] * first
    return result


def table_for(el, source, section, tree, repeated=frozenset(), titles=None, known=None):
    xpath = tree.getpath(el)
    occupied = {}
    widths = 0
    row_elements = [r for r in el.xpath(".//tr") if next(r.iterancestors("table"),None) is el and not any(hidden(p) for p in [r,*r.iterancestors()] if p is not el)]
    if len(row_elements) > 30000:
        raise ValueError("Oversized table row count")
    hdr = []
    bold = set()
    for i,r in enumerate(row_elements):
        cells = [c for c in r if tag(c) in {"td","th"} and not hidden(c)]
        col = 0
        for node in cells:
            while (i,col) in occupied:
                col += 1
            rs, cs = span(node,"rowspan"),span(node,"colspan")
            if col+cs > 512 or i+rs > 30000 or (len(occupied)+rs*cs)>250000:
                raise ValueError("Oversized table grid")
            text = clean(visible(node,skip_tables=True))
            value, unit = numeric(text)
            header = tag(node)=="th" or any(tag(a)=="thead" for a in r.iterancestors())
            if header and i not in hdr:
                hdr.append(i)
            if header or is_bold(node):
                bold.add((i,col))
            for y in range(i,i+rs):
                for x in range(col,col+cs):
                    if (y,x) in occupied:
                        raise ValueError("Overlapping table spans")
                    occupied[y,x] = Cell(row=y,col=x,rowspan=rs,colspan=cs,text=text,
                        numeric_value=value if (y,x)==(i,col) else None,unit_hint=unit,header=header,
                        covered=(y,x)!=(i,col),xpath=tree.getpath(node),ix_references=ix_references(node) if (y,x)==(i,col) else [])
            col+=cs
            widths=max(widths,col)
    height = max([len(row_elements),*(y+1 for y,x in occupied)])
    if height*widths > 300000:
        raise ValueError("Oversized rectangular table")
    rows = [[occupied.get((i,j)) for j in range(widths)] for i in range(height)]
    rows = drop_blank_rows(rows)
    if len(rows) != height:
        kept = {id(c): i for i, row in enumerate(rows) for c in row if c}
        hdr = sorted({kept[id(c)] for (y, _), c in occupied.items() if y in hdr and id(c) in kept})
        bold = {(kept[id(occupied[y, x])], x) for y, x in bold if id(occupied[y, x]) in kept}
        occupied = {(i, j): c for i, row in enumerate(rows) for j, c in enumerate(row) if c}
        height = len(rows)
    read_split_values(rows)
    nonempty=sum(bool(c.text) for c in occupied.values() if not c.covered)
    # Une ligne <th> qui contient des montants est une ligne de données à libellé <th>.
    hdr = [i for i in hdr if not any(c and not c.covered and not c.header and is_value(c) for c in rows[i])]
    repeated_headers = []
    text_only = False
    if not hdr:
        hdr, repeated_headers = infer_headers(rows, bold)
        # Un tableau de texte sans valeur garde son ancienne classification.
        text_only = not any(c and not c.covered and is_value(c) for row in rows for c in row)
        for i in [*hdr, *repeated_headers]:
            for c in rows[i]:
                if c:
                    c.header = True
    clear_labels(rows, [*hdr, *repeated_headers])
    number_count=sum(c.numeric_value is not None for c in occupied.values() if not c.covered)
    paths = []
    for j in range(widths):
        path=[]
        for i in sorted(hdr):
            c=rows[i][j]
            if c and c.text and c.text not in path:
                path.append(c.text)
        paths.append(path)
    caption = clean(" ".join(el.xpath("./caption//text()")))
    preceding = previous_text(el)
    context = f"{caption} {preceding}"
    m = re.search(r"\bin\s+(thousands|millions|billions)\b", context,re.I)
    scale = {"thousands":1000,"millions":1000000,"billions":1000000000}.get(m.group(1).lower()) if m else None
    unit = "USD" if re.search(r"\bUSD\b|U\.S\. dollars|\bdollars\b",context,re.I) else None
    if repeated_headers:
        header_warning = f"en-têtes répétés plus bas, lignes {', '.join(map(str, repeated_headers))} : header_paths décrit seulement le premier bloc"
    classification = "data" if height>=2 and widths>=2 and (number_count>=2 or hdr and not text_only) else ("layout" if not nonempty else "ambiguous")
    notes=[]
    after=next_text(el)
    if re.match(r"^(?:note\b|footnote\b|\(\d+\)|\*|see accompanying)",after,re.I):
        notes.append(after)
    titles = {} if titles is None else titles
    known = {} if known is None else known
    warnings = []
    if classification == "data" or number_count:
        near = {}
        title = table_title(el, rows, caption, repeated, titles, near)
        scale, unit, warnings = table_scale(rows, near, known)
        known[el] = (scale, unit)
        if repeated_headers:
            warnings.append(header_warning)
    else:
        # Puces et mises en page : comportement d'origine.
        title = caption or (preceding if len(preceding)<180 else None)
    return Table(table_id=digest([source.document_id,xpath])[:32],document_id=source.document_id,
                 xpath=xpath,section=section,title=title or None,warnings=warnings,
                 classification=classification,unit_hint=unit,scale_hint=scale,header_rows=sorted([*hdr,*repeated_headers]),
                 header_paths=paths,notes=notes,rows=rows)

def parse_html(path:Path, source:Source, registry:dict[str,Source]) -> ParsedDocument:
    parser=html.HTMLParser(no_network=True,recover=True, remove_comments=True,huge_tree=False)
    tree=html.parse(str(path),parser=parser)
    root=tree.getroot()
    anchors={}
    targets={}
    # Garder les nœuds en mémoire rend leur position stable.
    nodes=list(root.iter())
    position={el:i for i,el in enumerate(nodes)}
    for el in nodes:
        if hidden(el):
            continue
        for val in (el.get("id"),el.get("name")):
            if val and val not in anchors:
                anchors[val]=tree.getpath(el)
                targets[val]=el
    result=ParsedDocument(source=source,blocks=[],links=[],tables=[],images=[])
    section=None
    seen_heading=set()
    repeated=running_headers(root)
    titles={}
    known={}
    origins=[]
    small_tables={}
    def emit(el,kind,text="",**kwargs):
        xp=tree.getpath(el)
        origins.append(el)
        result.blocks.append(Block(block_id=digest([source.document_id,xp,len(result.blocks)])[:32],
                                  type=kind,xpath=xp,section=section,text=text,**kwargs))
    def image(el):
        xp=tree.getpath(el)
        src=el.get("src","")
        link=resolve_link(src,el.get("alt",""),xp,source,registry,anchors,True)
        result.links.append(link)
        caption=""
        for ancestor in el.iterancestors("figure"):
            caption=clean(" ".join(ancestor.xpath("./figcaption//text()"))); break
        nearby=clean(previous_text(el)+" "+next_text(el))
        if not caption:
            after=next_text(el)
            if re.match(r"^(?:figure|chart|exhibit)\b",after,re.I): caption=after
        iid=digest([source.document_id,xp])[:32]
        result.images.append(ImageOccurrence(image_id=iid,document_id=source.document_id,
            target_document_id=link.target_document_id,xpath=xp,section=section,src=src,alt=clean(el.get("alt")),
            caption=caption,nearby_text=nearby[:1000]))
        emit(el,"image",image_id=iid,target_document_id=link.target_document_id)
    def visit(el):
        nonlocal section
        if hidden(el):return
        t=tag(el)
        if t=="img":
            image(el);return
        if t=="table":
            table=table_for(el,source,section,tree,repeated,titles,known)
            result.tables.append(table)
            small_tables[table.table_id]=(small_table_line(el) or "") if table.classification!="data" else ""
            emit(el,"table",table_id=table.table_id)
            # Preserve nested tables and image occurrences; do not duplicate table text.
            for node in el.iterdescendants():
                if any(hidden(a) for a in [node,*node.iterancestors()]): continue
                if tag(node)=="table" and next(node.iterancestors("table"),None) is el: visit(node)
                elif tag(node)=="img" and next(node.iterancestors("table"),None) is el: image(node)
            return
        children=[c for c in el if not hidden(c)]
        direct_blocks=any(tag(c) in BLOCKS or any(tag(d) in BLOCKS for d in c.iterdescendants()) for c in children)
        if direct_blocks:
            if clean(el.text): emit(el,"paragraph",clean(el.text))
            for child in el:
                visit(child)
                if clean(child.tail): emit(el,"paragraph",clean(child.tail))
            return
        s=clean(visible(el))
        if not s: return
        # Ignore table-of-contents links as section boundaries, but preserve their visible text.
        links=[a for a in el.iter("a") if (a.get("href") or "").startswith("#")]
        old_nav=bool(links)
        # Un lien vers le haut (« retour au sommaire ») n'empêche pas d'être un titre.
        is_nav=any(position.get(targets.get(unquote(a.get("href")[1:])),len(nodes))>position[a] for a in links)
        heading=(t in {"h1","h2","h3","h4","h5","h6"} or bool(ITEM.match(s)) or bool(PART.match(s)))
        if heading and len(s)<=200 and not is_nav:
            normalized=s.casefold()
            # Cette section ne sert plus qu'aux images : elle entre dans la clé du cache
            # d'analyse, la changer relancerait l'OCR et la vision sur tous les filings.
            if not old_nav and (normalized!=section and normalized not in seen_heading or t.startswith("h") and len(t)==2):
                section=s
                seen_heading.add(normalized)
            emit(el,"heading",s,level=int(t[1]) if t in {"h1","h2","h3","h4","h5","h6"} else 2)
        else:
            emit(el,"list_item" if t=="li" else "paragraph",s)
    body=root.find("body")
    visit(body if body is not None else root)
    entries=toc_entries(root,position,targets)
    sections=locate_sections(result.blocks,origins,position,entries,repeated,small_tables)
    of_table={}
    for block,name in zip(result.blocks,sections):
        block.section=name
        if block.table_id: of_table[block.table_id]=name
    for table in result.tables: table.section=of_table[table.table_id]
    for el in root.iter("a"):
        if not any(hidden(x) for x in [el,*el.iterancestors()]) and el.get("href"):
            result.links.append(resolve_link(el.get("href"),clean(visible(el)),tree.getpath(el),source,registry,anchors))
    if not result.blocks:
        result.warnings.append("no visible blocks")
    if source.role != "exhibits" and not entries and not any(b.type=="heading" for b in result.blocks):
        result.warnings.append("no section headings identified; review")
    return result
