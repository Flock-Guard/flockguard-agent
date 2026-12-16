"""Run the gateway:  python -m flockguard   (reads settings from .env / environment)."""
import logging
import os

from .app import Gateway, create_api
from .config import Config


def _load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.split(" #", 1)[0].split("\t#", 1)[0]   # drop inline comments
            os.environ.setdefault(k.strip(), v.strip())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # httpx logs every request URL at INFO, and Telegram URLs contain the bot token
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _load_dotenv()
    gw = Gateway(Config())
    gw.start()
    import uvicorn

    uvicorn.run(create_api(gw), host=os.environ.get("FG_HOST", "0.0.0.0"), port=int(os.environ.get("FG_PORT", "8000")))


if __name__ == "__main__":
    main()
