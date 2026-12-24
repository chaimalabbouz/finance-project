"""Recherche par mots-clés (BM25). Qdrant ajoute lui-même la rareté des mots (IDF)."""
from __future__ import annotations

import re
import zlib
from collections import Counter

from qdrant_client.models import SparseVector

K1, B, AVERAGE_LENGTH = 1.2, 0.75, 220
STOPWORDS = set(
    "a an and are as at be been but by for from had has have if in into is it its not of on or our such than that the "
    "their these they this to was we were which will with what how much did does do who when where why "
    "au aux avec ce ces cette combien comment dans de des du elle en est et il la le les leur l d ou par pas "
    "pour que quel quelle quelles quels qui sa se ses son sont sur un une y qu s t n c j etait sont ete a-t-il "
    "amounts columns".split())

# Les documents sont en anglais : ces mots aident la recherche par mots-clés quand la question est en français.
FRENCH_TO_ENGLISH = {
    r"chiffres? d.affaires|revenus?|ventes": "revenue net sales",
    r"b[ée]n[ée]fices? nets?|r[ée]sultats? nets?": "net income",
    r"r[ée]sultats? op[ée]rationnels?|r[ée]sultats? d.exploitation": "operating income",
    r"pertes? op[ée]rationnelles?": "operating loss",
    r"b[ée]n[ée]fices? par action": "earnings per share diluted",
    r"marges? brutes?": "gross margin",
    r"dettes?": "debt", r"tr[ée]sorerie|liquidit[ée]s?": "cash liquidity",
    r"d[ée]p[ôo]ts?": "deposits", r"pr[êe]ts?": "loans", r"actifs?": "assets", r"passifs?": "liabilities",
    r"capitaux propres": "stockholders equity", r"dividendes?": "dividends",
    r"rachats? d.actions?": "share repurchase", r"imp[ôo]ts?": "income taxes",
    r"recherche et d[ée]veloppement|r ?& ?d": "research development",
    r"d[ée]penses?|charges?|co[ûu]ts?": "expense", r"investissements?": "capital expenditures investments",
    r"risques?": "risk", r"concurren\w+": "competition", r"cyber\w*|s[ée]curit[ée] informatique": "cybersecurity",
    r"approvisionnement|fournisseurs?": "supply suppliers", r"employ[ée]s?|salari[ée]s?|effectifs?": "employees",
    r"proc[èe]s|litiges?|judiciaires?": "legal proceedings", r"dirigeants?": "executive officers",
    r"segments?|secteurs?": "segment", r"centres? de donn[ée]es": "data center", r"publicit[ée]s?": "advertising",
    r"r[ée]glementations?": "regulation", r"taux d.int[ée]r[êe]ts?": "interest rate", r"cr[ée]dits?": "credit",
    r"acquisitions?|rachat d.entreprise": "acquisition", r"magasins?": "stores", r"p[ée]trole": "oil crude",
    r"gaz": "gas", r"intelligence artificielle|\bia\b": "artificial intelligence AI", r"pertes?": "losses",
}


def tokens(text: str) -> list[str]:
    words = re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]+", text.lower().replace("’", "'"))
    result = []
    for word in words:
        if word[0].isdigit():
            result.append(word.replace(",", ""))          # 383,285 devient 383285
        elif len(word) > 1 and word not in STOPWORDS:
            result.append(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)
    return result


def english_words(question: str) -> str:
    low = question.lower().replace("’", "'")
    return " ".join(english for french, english in FRENCH_TO_ENGLISH.items()
                    if re.search(rf"(?<!\w)(?:{french})(?!\w)", low))


def _vector(weights: dict[str, float]) -> SparseVector:
    by_index: dict[int, float] = {}
    for word, weight in weights.items():
        index = zlib.crc32(word.encode())
        by_index[index] = by_index.get(index, 0.0) + weight
    return SparseVector(indices=list(by_index), values=list(by_index.values()))


def document_vector(text: str) -> SparseVector:
    words = tokens(text)
    norm = K1 * (1 - B + B * len(words) / AVERAGE_LENGTH)
    return _vector({word: count * (K1 + 1) / (count + norm) for word, count in Counter(words).items()})


def query_vector(text: str) -> SparseVector | None:
    words = set(tokens(text))
    return _vector({word: 1.0 for word in words}) if words else None
