"""Readable Telegram messages.

The gateway and the agent write messages with a tiny bit of Markdown: **bold**, `code`,
"- " or "* " bullets, "# " headings. Telegram is sent HTML (parse_mode=HTML), so the stars
don't show up as stars: everything is escaped first, then those few marks become tags.
If Telegram refuses the HTML anyway, the notifier sends the plain text instead.
"""
from __future__ import annotations

import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
_BOLD_U = re.compile(r"__(.+?)__", re.S)
_CODE = re.compile(r"`([^`\n]+)`")
_HEAD = re.compile(r"^\s{0,3}#{1,4}\s+(.+?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[-*•]\s+")
_RULE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")


def to_html(text: str) -> str:
    out = []
    for line in html.escape(text or "", quote=False).split("\n"):
        if _RULE.match(line):
            out.append("")
            continue
        m = _HEAD.match(line)
        if m:
            line = f"**{m.group(1)}**"
        line = _BULLET.sub(lambda m: m.group(1) + "• ", line)
        out.append(line)
    s = "\n".join(out)
    s = _BOLD.sub(r"<b>\1</b>", s)
    s = _BOLD_U.sub(r"<b>\1</b>", s)
    s = _CODE.sub(r"<code>\1</code>", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def to_plain(text: str) -> str:
    """The same message without the marks (for the console and the plain-text fallback)."""
    s = _BOLD.sub(r"\1", text or "")
    s = _BOLD_U.sub(r"\1", s)
    s = _CODE.sub(r"\1", s)
    lines = []
    for line in s.split("\n"):
        m = _HEAD.match(line)
        lines.append(_BULLET.sub(lambda m: m.group(1) + "• ", m.group(1) if m else line))
    return "\n".join(lines).strip()


def chunks(text: str, limit: int = 3800) -> list[str]:
    """Split a long message on line breaks (Telegram's limit is 4096 characters), never inside a tag."""
    parts, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:                          # one very long line: cut it on a space
            cut = line.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if cur:
                parts.append(cur); cur = ""
            parts.append(line[:cut]); line = line[cut:].lstrip()
        if len(cur) + len(line) + 1 > limit:
            parts.append(cur); cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts or [""]


def bullets(items) -> str:
    return "\n".join(f"• {i}" for i in items if i)


def steps_list(text: str) -> str:
    """A worker task written as «1) … 2) …» on one line becomes one numbered step per line."""
    s = re.sub(r"\s*(?<![\d.])(\d{1,2})[)\-.]\s+", r"\n\1) ", " " + (text or "")).strip()
    return s if s.count("\n") >= 1 else (text or "").strip()
