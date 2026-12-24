"""Page HTML simple pour relire les chunks."""
from __future__ import annotations

from collections import defaultdict
from html import escape
from typing import Any

from .chunking import Result

KINDS = {"text": "Texte", "table": "Tableau", "image": "Image"}
STYLE = """
body{font:16px/1.5 system-ui,sans-serif;max-width:1000px;margin:0 auto;padding:1rem;color:#1c2430;background:#fff}
nav{position:sticky;top:0;background:#fff;padding:.6rem 0;border-bottom:1px solid #cfd6df}
input,select{font:inherit;padding:.35rem;margin-right:.5rem;max-width:100%}
article{border:1px solid #cfd6df;border-radius:6px;padding:.7rem 1rem;margin:1rem 0}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.5 ui-monospace,Consolas,monospace;margin:.5rem 0}
.contexte{background:#e8f0fb;padding:.2rem .4rem;border-radius:4px;overflow-wrap:anywhere}
small{color:#55606e;overflow-wrap:anywhere}.alerte{color:#a3260f}
"""
SCRIPT = """
const q=document.getElementById('q'),f=document.getElementById('f'),k=document.getElementById('k');
function show(){let n=0;for(const a of document.querySelectorAll('article')){
const ok=(!f.value||a.dataset.f===f.value)&&(!k.value||a.dataset.k===k.value)&&a.textContent.toLowerCase().includes(q.value.toLowerCase());
a.hidden=!ok;n+=ok}document.getElementById('n').textContent=n+' chunks affichés'}
for(const e of [q,f,k])e.addEventListener('input',show);show();
"""


def write_preview(path, results: list[tuple[dict[str, Any], Result]]) -> None:
    options, articles, removed = [], [], []
    for number, (row, result) in enumerate(results):
        name = f"{row['form_type']} · {row['name']} · {row['accession_number']}"
        options.append(f"<option value='{number}'>{escape(name)}</option>")
        for chunk in result.chunks:
            meta = chunk.metadata
            details = [KINDS[chunk.kind], f"{len(chunk.content)} caractères", meta["filename"]]
            if meta.get("parts", 1) > 1:
                details.append(f"partie {meta['part']} sur {meta['parts']}")
            alert = "<br><small class='alerte'>Échelle des montants non écrite dans le document</small>" if meta.get("scale_missing") else ""
            articles.append(
                f"<article data-f='{number}' data-k='{chunk.kind}'><span class='contexte'>{escape(chunk.context)}</span>"
                f"<pre>{escape(chunk.content)}</pre><small>{escape(' · '.join(details))} · "
                f"<a href='{escape(meta['url'], quote=True)}' target='_blank' rel='noopener'>document SEC</a></small>{alert}</article>")
        groups = defaultdict(list)
        for item in result.excluded:
            groups[item.reason].append(item.text)
        blocks = "".join(
            f"<details><summary>{len(texts)} × {escape(reason)}</summary><ul>"
            + "".join(f"<li>{escape(text or '(vide)')}</li>" for text in list(dict.fromkeys(texts))[:60]) + "</ul></details>"
            for reason, texts in groups.items())
        removed.append(f"<h3>{escape(name)}</h3>{blocks}")
    path.write_text(
        "<!doctype html><html lang='fr'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
        f"<title>Chunks à relire</title><style>{STYLE}</style><h1>Chunks à relire</h1>"
        "<p>La ligne bleue est le contexte ajouté au début de chaque chunk. Vérifie que chaque morceau se comprend tout seul.</p>"
        f"<nav><input id='q' placeholder='Chercher un mot' aria-label='Chercher un mot'><select id='f' aria-label='Filing'>"
        f"<option value=''>Tous les filings</option>{''.join(options)}</select><select id='k' aria-label='Type'>"
        "<option value=''>Tous les types</option><option value='text'>Texte</option><option value='table'>Tableau</option>"
        "<option value='image'>Image</option></select><span id='n'></span></nav>"
        f"{''.join(articles)}<h2>Ce qui a été enlevé</h2>{''.join(removed)}<script>{SCRIPT}</script></html>", encoding="utf-8")
