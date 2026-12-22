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
NUM = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")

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

def table_for(el, source, section, tree):
    xpath = tree.getpath(el)
    occupied = {}
    widths = 0
    row_elements = [r for r in el.xpath(".//tr") if next(r.iterancestors("table"),None) is el and not any(hidden(p) for p in [r,*r.iterancestors()] if p is not el)]
    if len(row_elements) > 30000:
        raise ValueError("Oversized table row count")
    hdr = []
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
    number_count=sum(c.numeric_value is not None for c in occupied.values() if not c.covered)
    nonempty=sum(bool(c.text) for c in occupied.values() if not c.covered)
    if not hdr and rows:
        # Infer only a leading year-labelled row, not arbitrary bold data cells.
        if sum(bool(c and re.fullmatch(r"(?:19|20)\d{2}",c.text)) for c in rows[0])>=2:
            hdr=[0]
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
    classification = "data" if height>=2 and widths>=2 and (number_count>=2 or hdr) else ("layout" if not nonempty else "ambiguous")
    notes=[]
    after=next_text(el)
    if re.match(r"^(?:note\b|footnote\b|\(\d+\)|\*|see accompanying)",after,re.I):
        notes.append(after)
    return Table(table_id=digest([source.document_id,xpath])[:32],document_id=source.document_id,
                 xpath=xpath,section=section,title=caption or (preceding if len(preceding)<180 else None),
                 classification=classification,unit_hint=unit,scale_hint=scale,header_rows=hdr,
                 header_paths=paths,notes=notes,rows=rows)

def parse_html(path:Path, source:Source, registry:dict[str,Source]) -> ParsedDocument:
    parser=html.HTMLParser(no_network=True,recover=True, remove_comments=True,huge_tree=False)
    tree=html.parse(str(path),parser=parser)
    root=tree.getroot()
    anchors={}
    for el in root.iter():
        if hidden(el):
            continue
        for val in (el.get("id"),el.get("name")):
            if val and val not in anchors:
                anchors[val]=tree.getpath(el)
    result=ParsedDocument(source=source,blocks=[],links=[],tables=[],images=[])
    section=None
    seen_heading=set()
    def emit(el,kind,text="",**kwargs):
        xp=tree.getpath(el)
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
            table=table_for(el,source,section,tree)
            result.tables.append(table)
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
        is_nav=bool(el.xpath(".//a[starts-with(@href, '#')]")) or (t=="a" and (el.get("href") or "").startswith("#"))
        heading=(t in {"h1","h2","h3","h4","h5","h6"} or bool(ITEM.match(s)) or bool(PART.match(s)))
        if heading and len(s)<=200 and not is_nav:
            normalized=s.casefold()
            if normalized!=section and normalized not in seen_heading or t.startswith("h") and len(t)==2:
                section=s
                seen_heading.add(normalized)
            emit(el,"heading",s,level=int(t[1]) if t in {"h1","h2","h3","h4","h5","h6"} else 2)
        else:
            emit(el,"list_item" if t=="li" else "paragraph",s)
    body=root.find("body")
    visit(body if body is not None else root)
    for el in root.iter("a"):
        if not any(hidden(x) for x in [el,*el.iterancestors()]) and el.get("href"):
            result.links.append(resolve_link(el.get("href"),clean(visible(el)),tree.getpath(el),source,registry,anchors))
    if not result.blocks:
        result.warnings.append("no visible blocks")
    if source.role != "exhibits" and not any(b.type=="heading" for b in result.blocks):
        result.warnings.append("no section headings identified; review")
    return result
