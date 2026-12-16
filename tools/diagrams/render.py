"""Render the Mermaid diagrams in tools/diagrams/src/*.mmd to PNG files in docs/diagrams/.

    python3 tools/diagrams/render.py              # all diagrams (needs Node.js (npx) and Chrome)
    python3 tools/diagrams/render.py db-02-erd    # only the named ones

The diagram labels are Arabic, so the font must have Arabic glyphs:
"IBM Plex Sans Arabic" first, then Noto Sans Arabic / DejaVu Sans as fallbacks.
Only PNG is written (3x pixels, white background); the docs embed the PNG.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
OUT = HERE.parents[1] / "docs" / "diagrams"
PNG_SCALE = 3          # PNG at 3x pixels (sharp when zoomed)
FONT = '"IBM Plex Sans Arabic", "Noto Sans Arabic", "DejaVu Sans", Arial, sans-serif'
CONFIG = {"theme": "default", "fontFamily": FONT, "htmlLabels": True,
          "flowchart": {"htmlLabels": True, "nodeSpacing": 50, "rankSpacing": 60, "wrappingWidth": 400},
          "themeVariables": {"fontSize": "16px", "fontFamily": FONT},
          # unicode-bidi: plaintext = each label line takes its direction from its first letter,
          # so an Arabic label reads right to left and a label starting with a file name stays LTR
          "themeCSS": "* { font-family: %s !important; } "
                      "span, p, div, text, tspan { unicode-bidi: plaintext; }" % FONT,
          "er": {"fontSize": 16}, "sequence": {"actorFontSize": 16, "messageFontSize": 15, "noteFontSize": 14,
                                               "actorFontFamily": FONT, "messageFontFamily": FONT,
                                               "noteFontFamily": FONT}}


def chrome() -> str:
    for c in ("google-chrome", "chromium", "chromium-browser"):
        if shutil.which(c):
            return shutil.which(c)
    sys.exit("Chrome or Chromium is needed")


def main() -> None:
    sources = sorted(SRC.glob("*.mmd"))
    if len(sys.argv) > 1:
        sources = [s for s in sources if s.stem in sys.argv[1:]]
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "config.json").write_text(json.dumps(CONFIG))
        (t / "puppeteer.json").write_text(json.dumps({"executablePath": chrome(), "args": ["--no-sandbox"]}))
        env = {**os.environ, "PUPPETEER_SKIP_DOWNLOAD": "1"}
        mmdc = [shutil.which("mmdc")] if shutil.which("mmdc") else ["npx", "-y", "-p", "@mermaid-js/mermaid-cli", "mmdc"]
        for src in sources:
            out = OUT / f"{src.stem}.png"
            subprocess.run([*mmdc, "-q", "-i", str(src), "-o", str(out), "-c", str(t / "config.json"),
                            "-p", str(t / "puppeteer.json"), "-b", "white", "-s", str(PNG_SCALE)],
                           check=True, env=env)
            print(out.relative_to(HERE.parents[1]))


if __name__ == "__main__":
    main()
