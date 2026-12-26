"""Which files of dashboard/ the web servers may hand out (audit, 22 Dec).

Only the app itself: its pages, styles, scripts, fonts, icons. Never the servers' code, the tests,
example config, or a database kept in the folder (the portal's default `portal.db` lives here)."""
from __future__ import annotations

PAGES = {"/", "/index.html", "/login.html", "/signup.html", "/offline.html", "/how.html", "/manifest.webmanifest", "/sw.js"}
FOLDERS = ("/css/", "/js/", "/fonts/", "/icons/", "/vendor/")
TYPES = (".css", ".js", ".mjs", ".woff2", ".png", ".svg", ".ico", ".webp", ".txt")


def allowed(path: str) -> bool:
    if "\\" in path or "/." in path or "//" in path or "%" in path:
        return False                      # no hidden files, no tricks with encoded or doubled slashes
    if path in PAGES:
        return True
    return path.startswith(FOLDERS) and path.endswith(TYPES)
