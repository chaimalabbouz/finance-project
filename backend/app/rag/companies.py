"""Noms lisibles des entreprises, et façons de les écrire dans une question."""
from __future__ import annotations

import re

# Les filings d'Exxon sont tous sous l'ancien CIK 0000034088, qui n'a pas de ticker en base.
COMPANIES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "0000320193": ("Apple", "AAPL", ("apple", "aapl")),
    "0000789019": ("Microsoft", "MSFT", ("microsoft", "msft")),
    "0001045810": ("NVIDIA", "NVDA", ("nvidia", "nvda")),
    "0001018724": ("Amazon", "AMZN", ("amazon", "amzn")),
    "0001652044": ("Alphabet (Google)", "GOOGL", ("alphabet", "google", "googl", "goog")),
    "0001326801": ("Meta (Facebook)", "META", ("meta", "facebook")),
    "0000019617": ("JPMorgan Chase", "JPM", ("jpmorgan", "jp morgan", "jpm", "j.p. morgan")),
    "0000104169": ("Walmart", "WMT", ("walmart", "wmt")),
    "0000034088": ("Exxon Mobil", "XOM", ("exxonmobil", "exxon mobil", "exxon", "xom")),
}


# Produits qui désignent une entreprise sans la nommer. Ils restent utiles comme mots-clés.
PRODUCTS = {"aws": "0001018724", "azure": "0000789019", "linkedin": "0000789019", "youtube": "0001652044",
            "instagram": "0001326801", "whatsapp": "0001326801", "reality labs": "0001326801"}


def display(cik: str, name: str, ticker: str | None) -> tuple[str, str | None]:
    known = COMPANIES.get(cik)
    return (known[0], known[1]) if known else (name, ticker)


def find_companies(question: str) -> list[str]:
    low = question.lower()
    names = {cik: [*aliases, *(product for product, owner in PRODUCTS.items() if owner == cik)]
             for cik, (_, _, aliases) in COMPANIES.items()}
    return [cik for cik, words in names.items()
            if any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", low) for word in words)]


def alias_words() -> set[str]:
    return {word for _, _, aliases in COMPANIES.values() for alias in aliases for word in re.findall(r"\w+", alias)}
