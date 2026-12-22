"""Selected non-HTML exhibits. No claim of lossless table reconstruction from PDF."""
from pathlib import Path
from .contracts import Source,ParsedDocument,Block,digest
from .html_parser import clean,ITEM

def parse_other(path:Path,source:Source):
    warnings=[]
    if source.mime_type=="application/pdf":
        from pypdf import PdfReader
        reader=PdfReader(str(path),strict=False)
        if reader.is_encrypted:raise ValueError("Encrypted PDF is unsupported")
        pages=[p.extract_text() or "" for p in reader.pages]
        if any(not clean(p) for p in pages):
            warnings.append("PDF pages with no text; scanned PDF requires separate OCR")
        warnings.append("PDF text extraction only; verify layout and tables")
    else:
        try: pages=[path.read_text(encoding="utf-8-sig")]
        except UnicodeDecodeError:
            pages=[path.read_text(encoding="cp1252",errors="replace")]
            warnings.append("Text decoded using cp1252 fallback")
    blocks=[];section=None
    for i,page in enumerate(pages):
        for j,line in enumerate(page.splitlines()):
            line=clean(line)
            if not line:continue
            kind="heading" if ITEM.match(line) and len(line)<=200 else "paragraph"
            if kind=="heading":section=line
            xp=f"page:{i+1}/line:{j+1}"
            blocks.append(Block(block_id=digest([source.document_id,xp])[:32],type=kind,xpath=xp,section=section,text=line))
    return ParsedDocument(source=source,blocks=blocks,tables=[],images=[],links=[],warnings=warnings)
