"""Turn one raw arXiv snapshot record into a ScholarSearch document (T07).

Pure functions, no I/O: the same cleaning feeds Elasticsearch ingestion and
the PostgreSQL baseline (T19). Field rules: DESIGN.md §2 (source quirks) and
§3.2 (derived fields). Missing values are left out of the document, never
stored as null or "".
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from scholarsearch import taxonomy

# ---------------------------------------------------------------- text

_WS = re.compile(r"\s+")


def normalize_ws(text: str | None) -> str:
    """Collapse line breaks and runs of spaces; LaTeX is kept as-is."""
    return _WS.sub(" ", text or "").strip()


# TeX accent commands seen in arXiv author names -> Unicode combining marks.
_ACCENTS = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b",
    "c": "\u0327", "k": "\u0328", "r": "\u030a",
}
_SPECIAL = {r"\ss": "ß", r"\o": "ø", r"\O": "Ø", r"\l": "ł", r"\L": "Ł", r"\aa": "å",
            r"\AA": "Å", r"\ae": "æ", r"\AE": "Æ", r"\oe": "œ", r"\i": "ı", r"\j": "ȷ"}
# \"o  \"{o}  {\"o}  \'{\i}  \c{c}  \v c
_ACCENT_RE = re.compile(r"\\([\"'`^~=.])\s*\{?\s*(\\?[A-Za-z])\s*\}?|\\([uvHckr])(?:\s*\{\s*(\\?[A-Za-z])\s*\}|\s+([A-Za-z]))")
# a TeX control word swallows one following space ("Stra\ss e" -> "Straße")
_SPECIAL_RE = re.compile(r"\\(ss|aa|AA|ae|AE|oe|o|O|l|L|i|j)(?![A-Za-z]) ?")


def detex(name: str) -> str:
    """Convert TeX accents in a name to Unicode: ``Schr\\"odinger`` -> ``Schrödinger``."""
    if "\\" not in name and "{" not in name:
        return name

    def accent(m: re.Match) -> str:
        cmd = m.group(1) or m.group(3)
        base = m.group(2) or m.group(4) or m.group(5)
        base = _SPECIAL.get(base, base.lstrip("\\"))
        if base == "ı":  # dotless i + accent renders as an accented i
            base = "i"
        return unicodedata.normalize("NFC", base + _ACCENTS[cmd])

    out = _ACCENT_RE.sub(accent, name)
    out = _SPECIAL_RE.sub(lambda m: _SPECIAL["\\" + m.group(1)], out)
    out = out.replace("{", "").replace("}", "")
    return normalize_ws(out)


# ---------------------------------------------------------------- authors

_SPLIT_AUTHORS = re.compile(r",\s*|\s+and\s+")


def author_names(authors_parsed: list[list[str]] | None, authors_raw: str | None = None) -> list[str]:
    """``[[last, first, suffix], ...]`` -> ``["First Last Suffix", ...]``, de-duplicated in order.

    Falls back to splitting the free-text ``authors`` string when
    ``authors_parsed`` is missing.
    """
    names: list[str] = []
    if authors_parsed:
        for parts in authors_parsed:
            parts = list(parts) + ["", "", ""]
            last, first, suffix = (normalize_ws(p) for p in parts[:3])
            name = " ".join(p for p in (first, last, suffix) if p)
            names.append(detex(name))
    elif authors_raw:
        names = [detex(normalize_ws(a)) for a in _SPLIT_AUTHORS.split(authors_raw)]
    seen: set[str] = set()
    out = []
    for n in names:
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


# ---------------------------------------------------------------- dates

def parse_rfc2822(value: str | None) -> datetime | None:
    """``Mon, 2 Apr 2007 19:18:42 GMT`` -> aware UTC datetime (None if unparseable)."""
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_ymd(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ---------------------------------------------------------------- document

def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def to_doc(rec: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Return ``(arxiv_id, document)`` or ``None`` for an unusable record.

    A record is unusable without an id, a title or at least one category.
    """
    arxiv_id = normalize_ws(rec.get("id"))
    title = normalize_ws(rec.get("title"))
    categories = _dedupe((rec.get("categories") or "").split())
    if not arxiv_id or not title or not categories:
        return None

    doc: dict[str, Any] = {
        "arxiv_id": arxiv_id,
        "title": title,
        "title_suggest": title,
        "categories": categories,
        "primary_category": categories[0],  # first listed = primary (DESIGN §2, checked in T03)
        "archives": taxonomy.archives_for_categories(categories),
        "groups": taxonomy.groups_for_categories(categories),
        "has_embedding": False,
    }
    if not doc["groups"]:  # every archive unknown to the taxonomy: leave the field out
        del doc["groups"]

    abstract = normalize_ws(rec.get("abstract"))
    if abstract:
        doc["abstract"] = abstract

    authors = author_names(rec.get("authors_parsed"), rec.get("authors"))
    if authors:
        doc["authors"] = authors

    versions = rec.get("versions") or []
    published = parse_rfc2822(versions[0].get("created")) if versions else None
    updated = parse_ymd(rec.get("update_date"))
    published = published or updated
    if published:
        doc["published"] = published.isoformat()
        doc["year"] = published.year
    if updated:
        doc["updated"] = updated.date().isoformat()
    if versions:
        doc["version_count"] = len(versions)

    dois = _dedupe(d.lower() for d in (rec.get("doi") or "").split())
    if dois:
        doc["doi"] = dois if len(dois) > 1 else dois[0]

    for src, dst in (("journal-ref", "journal_ref"), ("comments", "comments"), ("license", "license")):
        val = normalize_ws(rec.get(src))
        if val:
            doc[dst] = val

    return arxiv_id, doc
