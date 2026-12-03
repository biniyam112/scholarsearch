"""Start the web interface.

    python -m scholarsearch.web                    # http://127.0.0.1:8600
    python -m scholarsearch.web --preload-model    # load the embedding model at start-up
    python -m scholarsearch.web --protect          # require a password (before sharing through a tunnel)
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import sys
import threading
from pathlib import Path

PASSWORD_FILE = Path(__file__).resolve().parents[2] / "data" / "web-password.txt"  # data/ is gitignored


def load_password(path: Path = PASSWORD_FILE) -> str:
    """``WEB_PASSWORD`` if set, otherwise the saved password, otherwise a new random one saved to ``path``."""
    if os.environ.get("WEB_PASSWORD"):
        return os.environ["WEB_PASSWORD"]
    if path.is_file() and path.read_text(encoding="utf-8").strip():
        return path.read_text(encoding="utf-8").strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(18)
    path.write_text(password + "\n", encoding="utf-8")
    return password


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this machine only)")
    ap.add_argument("--port", type=int, default=8600)
    ap.add_argument("--preload-model", action="store_true",
                    help="load the embedding model in the background now, so the first vector search is quick")
    ap.add_argument("--protect", action="store_true",
                    help="require sign-in as 'scholar' with the password in WEB_PASSWORD or data/web-password.txt")
    args = ap.parse_args(argv)

    import uvicorn

    from scholarsearch.web.server import create_app

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    password = load_password() if args.protect else None
    if password:
        source = "WEB_PASSWORD" if os.environ.get("WEB_PASSWORD") else str(PASSWORD_FILE)
        print(f"sign-in required: user 'scholar', password from {source}")
    if args.host not in ("127.0.0.1", "localhost", "::1") and not password:
        print("warning: this page has no login and uses the cluster credentials from .env; "
              "listen beyond this machine only on a network you trust", file=sys.stderr)
    if args.preload_model:
        from scholarsearch.embed.query import get_model

        threading.Thread(target=get_model, daemon=True, name="preload-model").start()
    uvicorn.run(create_app(password=password), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
