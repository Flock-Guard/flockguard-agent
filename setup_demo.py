"""One-time setup for the FlockGuard demo (judges, new team members).

    python3 setup_demo.py          (Windows: py setup_demo.py)

It needs Python 3.11 or newer and internet for the first install. It:
  1. creates gateway/.venv and sim/twin/.venv and installs their requirements;
  2. creates gateway/.env from gateway/.env.example (if it doesn't exist yet), with a random
     FG_API_TOKEN, and asks for your DeepSeek API key (hidden input; Enter = add it later);
  3. checks that the gateway imports and that the key works (one balance request, no tokens used).
Nothing leaves your machine except the pip downloads and that one balance check.
Then:  python3 run_demo.py
"""
from __future__ import annotations

import getpass
import json
import secrets
import subprocess
import sys
import urllib.request
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BIN = "Scripts" if sys.platform == "win32" else "bin"
EXE = ".exe" if sys.platform == "win32" else ""
ENVS = [(ROOT / "gateway", ROOT / "gateway" / "requirements.txt"),
        (ROOT / "sim" / "twin", ROOT / "sim" / "twin" / "requirements.txt")]


def say(msg: str) -> None:
    print(msg, flush=True)


def make_venv(where: Path, req: Path) -> Path:
    py = where / ".venv" / BIN / ("python" + EXE)
    if not py.exists():
        say(f"  creating {where.relative_to(ROOT)}/.venv")
        venv.create(where / ".venv", with_pip=True)
    say(f"  installing {req.relative_to(ROOT)} (first time: a few minutes)")
    subprocess.run([str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", str(req)], check=True)
    return py


def env_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def set_value(lines: list[str], key: str, value: str) -> list[str]:
    for i, line in enumerate(lines):
        if line.startswith(key + "="):
            lines[i] = f"{key}={value}"
            return lines
    return lines + [f"{key}={value}"]


def get_value(lines: list[str], key: str) -> str:
    for line in lines:
        if line.startswith(key + "="):
            return line.split("=", 1)[1].split("#")[0].strip()
    return ""


def check_key(base_url: str, key: str) -> str:
    if "deepseek" not in base_url:
        return "not checked (not DeepSeek)"
    req = urllib.request.Request(base_url.rstrip("/") + "/user/balance", headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            info = json.load(r)
        ok = info.get("is_available")
        bal = ", ".join(f"{b['total_balance']} {b['currency']}" for b in info.get("balance_infos", []))
        return f"works (balance {bal})" if ok else f"accepted, but the account has no balance ({bal})"
    except urllib.error.HTTPError as e:
        return f"REFUSED by DeepSeek (HTTP {e.code}): check the key"
    except Exception as e:                                   # noqa: BLE001
        return f"could not reach DeepSeek ({type(e).__name__}): check the internet"


def main() -> int:
    if sys.version_info < (3, 11):
        say(f"Python 3.11 or newer is needed (this is {sys.version.split()[0]}).\n"
            "  Ubuntu 22.04:  sudo apt install python3.11 python3.11-venv   then:  python3.11 setup_demo.py\n"
            "  Windows/macOS: install Python 3.11+ from https://www.python.org/downloads/")
        return 1
    say("1/3 Python environments")
    pys = [make_venv(w, r) for w, r in ENVS]

    say("2/3 settings (gateway/.env)")
    env_path, example = ROOT / "gateway" / ".env", ROOT / "gateway" / ".env.example"
    lines = env_lines(env_path) or env_lines(example)
    if not get_value(lines, "FG_API_TOKEN"):
        lines = set_value(lines, "FG_API_TOKEN", secrets.token_urlsafe(24))
    key = get_value(lines, "FG_LLM_API_KEY")
    if not key and sys.stdin.isatty():
        say("  The AI agent needs an OpenAI-compatible API key (DeepSeek: https://platform.deepseek.com/api_keys).")
        key = getpass.getpass("  DeepSeek API key (hidden; Enter = skip, add it to gateway/.env later): ").strip()
        if key:
            lines = set_value(lines, "FG_LLM_API_KEY", key)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
    say(f"  {env_path.relative_to(ROOT)} ready (git ignores it; never share it)")

    say("3/3 checks")
    r = subprocess.run([str(pys[0]), "-c", "import flockguard.app, flockguard.agent; print('ok')"],
                       cwd=ROOT / "gateway", capture_output=True, text=True)
    say(f"  gateway imports: {r.stdout.strip() or r.stderr.strip().splitlines()[-1]}")
    if key:
        say(f"  AI key: {check_key(get_value(lines, 'FG_LLM_BASE_URL') or 'https://api.deepseek.com', key)}")
    else:
        say("  AI key: not set. The house, rules, dashboard and approvals run, but the agent stays off.")
    say("\nDone. Start the demo with:\n    python3 run_demo.py" + ("        (Windows: py run_demo.py)" if sys.platform == "win32" else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
