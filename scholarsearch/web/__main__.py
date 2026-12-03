"""Start the web interface.

    python -m scholarsearch.web                    # http://127.0.0.1:8600
    python -m scholarsearch.web --preload-model    # load the embedding model at start-up
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this machine only)")
    ap.add_argument("--port", type=int, default=8600)
    ap.add_argument("--preload-model", action="store_true",
                    help="load the embedding model in the background now, so the first vector search is quick")
    args = ap.parse_args(argv)

    import uvicorn

    from scholarsearch.web.server import create_app

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("warning: this page has no login and uses the cluster credentials from .env; "
              "listen beyond this machine only on a network you trust", file=sys.stderr)
    if args.preload_model:
        from scholarsearch.embed.query import get_model

        threading.Thread(target=get_model, daemon=True, name="preload-model").start()
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
