"""Text for farm workers carries no handbook page, table or figure numbers (owner's choice, 16 Dec):
"(ص 33)" or "(Table 6.1 p. 68)" means nothing to the person in the barn. The references stay in the
code comments (reference.py) for whoever checks the values."""
from __future__ import annotations

import re

_REF = (r"(?:\bpp?\.\s?\d|\bpages?\s\d|ص\.?\s?\d|صفحة|الصفحة|صفحات|\bTables?\s\d|\bFigures?\s\d|"
        r"الجدول\s?\d|جدول\s?\d|الشكل\s?\d)")
# a whole parenthesis that is only (or mostly) a citation: "(ص 33)", "(Table 5.7 p. 60; flow ...)"
_PAREN = re.compile(r"\s*[(（][^()（）]*" + _REF + r"[^()（）]*[)）]", re.I)
# a citation left in the running text: "، ص 33" or " p. 57"
_BARE = re.compile(r"\s*[،,;؛]?\s*(?:\bpp?\.|ص\.?|صفحة|الصفحة)\s?\d+(?:\s?[-–،,]\s?\d+)*", re.I)

# "Table 6.1: ideal ..." or "الجدول 6.1"
_TABLE = re.compile(r"\s*(?:\bTables?|\bFigures?|الجدول|جدول|الشكل)\s?\d+(?:\.\d+)?\s?:?", re.I)


def no_pages(text: str) -> str:
    if not isinstance(text, str) or not text:
        return text
    out = _TABLE.sub("", _BARE.sub("", _PAREN.sub("", text))).strip()
    return re.sub(r"[ \t]+([.,،:;؛])", r"\1", re.sub(r"[ \t]{2,}", " ", out))


def strip_pages(obj):
    """no_pages on every string inside dicts and lists."""
    if isinstance(obj, str):
        return no_pages(obj)
    if isinstance(obj, list):
        return [strip_pages(x) for x in obj]
    if isinstance(obj, dict):
        return {k: strip_pages(v) for k, v in obj.items()}
    return obj
