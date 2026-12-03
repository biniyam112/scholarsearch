"""HTTP API and static page for the ScholarSearch web interface.

A thin JSON layer over the *frozen search contract* (DESIGN.md §6.2). Like the
Streamlit app, it never writes an Elasticsearch query itself: everything comes
from ``search``, ``suggest``, ``related`` and ``trends``.

Pagination without changing the contract
----------------------------------------
``search()`` takes a ``size`` and no offset, so page *p* is served by asking for
``p * PER_PAGE + 1`` results and returning the last page of them; the extra one
says whether a next page exists. Results stop at ``MAX_RESULTS``: hybrid search
fuses two lists of 50 (so there are never more than 100 fused results), and
nobody reads past ten pages.
"""

from __future__ import annotations

import base64
import hmac
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, astuple
from pathlib import Path
from typing import Any, Callable

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search import search
from scholarsearch.search.autocomplete import suggest
from scholarsearch.search.facets import TREND_FIELDS, trends
from scholarsearch.search.related import related
from scholarsearch.taxonomy import GROUP_NAMES

log = logging.getLogger("scholarsearch.web")

STATIC = Path(__file__).resolve().parent / "static"
MODES = ("keyword", "vector", "hybrid")
PER_PAGE = 10
MAX_RESULTS = 100
MAX_PAGE = MAX_RESULTS // PER_PAGE
COUNT_CAP = 10_000  # Elasticsearch stops counting matches here
MAX_QUERY_CHARS = 500
MAX_VALUES = 30  # per filter list
SEED_CATEGORIES = 40
OPTIONS_TTL_S = 3600
CACHE_TTL_S = 120  # short: an index swap shows up within two minutes
CACHE_ENTRIES = 64
CATEGORY_RE = re.compile(r"^[A-Za-z][A-Za-z-]*(\.[A-Za-z-]+)?$")
ARXIV_ID_RE = re.compile(r"^(\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7})$")

SECURITY_HEADERS = {
    # no third-party scripts, styles or fonts: the page is self-contained and works offline
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; "
                               "base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class BadRequest(ValueError):
    """A parameter the client sent is missing or invalid."""


# ---------------------------------------------------------------- parameters (pure)

def parse_filters(params) -> Filters:
    def values(name: str) -> list[str]:
        out = [v.strip() for v in params.getlist(name) if v.strip()]
        if len(out) > MAX_VALUES:
            raise BadRequest(f"too many values for {name}")
        if any(len(v) > 200 for v in out):
            raise BadRequest(f"a value for {name} is too long")
        return out

    def year(name: str) -> int | None:
        raw = (params.get(name) or "").strip()
        if not raw:
            return None
        if not raw.isdigit() or not 1900 <= int(raw) <= 2100:
            raise BadRequest(f"{name} must be a year")
        return int(raw)

    groups = values("group")
    if any(g not in GROUP_NAMES for g in groups):
        raise BadRequest("unknown group")
    categories = values("category")
    if any(not CATEGORY_RE.match(c) for c in categories):
        raise BadRequest("category must look like cs.LG")
    year_from, year_to = year("year_from"), year("year_to")
    if year_from is not None and year_to is not None and year_from > year_to:
        raise BadRequest("year_from is after year_to")
    return Filters(groups=groups, categories=categories, year_from=year_from, year_to=year_to,
                   authors=values("author"), only_embedded=params.get("only_embedded") in ("1", "true"))


def parse_query(params) -> str:
    q = (params.get("q") or "").strip()
    if not q:
        raise BadRequest("q is required")
    if len(q) > MAX_QUERY_CHARS:
        raise BadRequest(f"q is longer than {MAX_QUERY_CHARS} characters")
    return q


def parse_page(params) -> int:
    raw = params.get("page") or "1"
    if not raw.isdigit() or not 1 <= int(raw) <= MAX_PAGE:
        raise BadRequest(f"page must be between 1 and {MAX_PAGE}")
    return int(raw)


# ---------------------------------------------------------------- results (pure)

def request_size(page: int, mode: str = "keyword") -> int:
    # hybrid fuses the same two lists of 50 whatever the size, so take everything once: every page then
    # comes from one cached answer
    return MAX_RESULTS if mode == "hybrid" else min(page * PER_PAGE + 1, MAX_RESULTS)


class RecentResults:
    """A small time-limited cache, so Back, a repeated search or a hybrid page flip does not search again."""

    def __init__(self, ttl_s: float = CACHE_TTL_S, entries: int = CACHE_ENTRIES, clock=time.monotonic):
        self.ttl_s, self.entries, self.clock = ttl_s, entries, clock
        self._items: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get_or_compute(self, key: tuple, compute: Callable[[], Any]) -> Any:
        with self._lock:
            found = self._items.get(key)
            if found and self.clock() - found[0] < self.ttl_s:
                self._items.move_to_end(key)
                return found[1]
        value = compute()  # outside the lock: one slow search must not hold up the others
        with self._lock:
            self._items[key] = (self.clock(), value)
            self._items.move_to_end(key)
            while len(self._items) > self.entries:
                self._items.popitem(last=False)
        return value


def total_label(mode: str, total: int) -> str:
    if mode == "vector":  # kNN returns the nearest neighbours; there is no "number of matches"
        return "Closest papers by meaning"
    if mode == "hybrid":
        return f"{total:,} fused results"
    return f"{COUNT_CAP:,}+ matches" if total >= COUNT_CAP else f"{total:,} match{'' if total == 1 else 'es'}"


def page_payload(resp: SearchResponse, mode: str, page: int) -> dict[str, Any]:
    end = page * PER_PAGE
    hits = resp.hits[end - PER_PAGE:end]
    has_next = len(resp.hits) > end and page < MAX_PAGE
    if mode == "vector":  # the number of pages is only known one page ahead
        total_pages = page + 1 if has_next else (page if hits else 0)
        pages_exact = not has_next
    else:
        total_pages = math.ceil(min(resp.total, MAX_RESULTS) / PER_PAGE)
        pages_exact = True
        has_next = page < total_pages
    return {
        "mode": mode,
        "page": page,
        "per_page": PER_PAGE,
        "max_results": MAX_RESULTS,
        "hits": [asdict(h) for h in hits],
        "total": resp.total,
        "total_label": total_label(mode, resp.total),
        "total_pages": total_pages,
        "pages_exact": pages_exact,
        "has_next": has_next,
        "took_ms": round(resp.took_ms),
        "facets": None if resp.facets is None else {
            name: [{"key": k, "count": c} for k, c in pairs] for name, pairs in resp.facets.items()
        },
    }


# ---------------------------------------------------------------- password (for sharing beyond this machine)

USERNAME = "scholar"


def authorized(header: str, password: str) -> bool:
    """Check an HTTP Basic ``Authorization`` header without leaking timing information."""
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        given = base64.b64decode(encoded.strip(), validate=True)
    except ValueError:
        return False
    return hmac.compare_digest(given, f"{USERNAME}:{password}".encode())


# ---------------------------------------------------------------- application

def create_app(es_factory: Callable[[], Any] | None = None, password: str | None = None):
    """Build the ASGI app. ``es_factory`` lets tests supply a fake client; with ``password`` every request
    (page, assets and API) needs HTTP Basic sign-in as ``scholar``."""
    state: dict[str, Any] = {"es": None, "categories": None, "categories_at": 0.0}
    lock = threading.Lock()
    recent = RecentResults()

    def es():
        with lock:
            if state["es"] is None:
                if es_factory is not None:
                    state["es"] = es_factory()
                else:
                    from scholarsearch.config import get_client

                    state["es"] = get_client()
            return state["es"]

    def api(handler: Callable[[Request], Any]):
        """Run a handler (in Starlette's thread pool), turning errors into small JSON answers."""
        def endpoint(request: Request) -> Response:
            try:
                return JSONResponse(handler(request))
            except BadRequest as exc:
                return JSONResponse({"error": "bad_request", "message": str(exc)}, status_code=400)
            except Exception:  # details go to the log, not to the browser
                log.exception("%s failed", request.url.path)
                return JSONResponse({"error": "unavailable",
                                     "message": "The search cluster did not answer. Try again in a moment."},
                                    status_code=502)
        return endpoint

    def health(request: Request) -> Response:
        try:
            ok = bool(es().ping())
        except Exception:
            ok = False
        return JSONResponse({"ok": ok})

    def do_search(request: Request) -> dict:
        p = request.query_params
        q, page, filters = parse_query(p), parse_page(p), parse_filters(p)
        mode = p.get("mode") or "keyword"
        if mode not in MODES:
            raise BadRequest(f"mode must be one of {', '.join(MODES)}")
        size = request_size(page, mode)
        key = (q, mode, size, repr(astuple(filters)))
        resp = recent.get_or_compute(key, lambda: search(es(), q, mode, filters, size=size))
        return {"query": q, **page_payload(resp, mode, page)}

    def do_suggest(request: Request) -> dict:
        q = (request.query_params.get("q") or "").strip()[:MAX_QUERY_CHARS]
        if len(q) < 2:
            return {"suggestions": []}
        found = suggest(es(), q, size=6, filters=parse_filters(request.query_params))
        return {"suggestions": [asdict(s) for s in found]}

    def do_related(request: Request) -> dict:
        arxiv_id = request.path_params["arxiv_id"]
        if not ARXIV_ID_RE.match(arxiv_id):
            raise BadRequest("not an arXiv id")
        return {"arxiv_id": arxiv_id, "hits": [asdict(h) for h in related(es(), arxiv_id, size=8).hits]}

    def do_trends(request: Request) -> dict:
        by = request.query_params.get("by") or "groups"
        if by not in TREND_FIELDS:
            raise BadRequest(f"by must be one of {', '.join(sorted(TREND_FIELDS))}")
        return {"by": by, **trends(es(), filters=parse_filters(request.query_params), by=by, top=8)}

    def do_options(request: Request) -> dict:
        """What the filter panel can offer before any search. Never fails: categories may be empty."""
        now = time.time()
        if state["categories"] is None or now - state["categories_at"] > OPTIONS_TTL_S:
            try:
                data = trends(es(), filters=Filters(), by="primary_category", top=SEED_CATEGORIES)
                state["categories"], state["categories_at"] = list(data.get("series", {})), now
            except Exception:
                log.warning("could not list categories", exc_info=True)
        return {"groups": [{"code": c, "name": n} for c, n in GROUP_NAMES.items()],
                "categories": state["categories"] or []}

    def index(request: Request) -> Response:
        return FileResponse(STATIC / "index.html")

    app = Starlette(routes=[
        Route("/", index),
        Route("/api/health", health),
        Route("/api/search", api(do_search)),
        Route("/api/suggest", api(do_suggest)),
        Route("/api/related/{arxiv_id:path}", api(do_related)),
        Route("/api/trends", api(do_trends)),
        Route("/api/options", api(do_options)),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ])

    async def with_headers(scope, receive, send):
        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += [(k.lower().encode(), v.encode()) for k, v in SECURITY_HEADERS.items()]
                if not scope.get("path", "").startswith("/api/"):
                    headers.append((b"cache-control", b"no-cache"))  # always revalidate the page and assets
                message = {**message, "headers": headers}
            await send(message)

        if scope["type"] == "http" and password is not None:
            given = dict(scope.get("headers", [])).get(b"authorization", b"").decode("latin-1")
            if not authorized(given, password):
                denied = Response("Sign in to use ScholarSearch.", status_code=401, media_type="text/plain",
                                  headers={"WWW-Authenticate": 'Basic realm="ScholarSearch", charset="UTF-8"'})
                await denied(scope, receive, send_wrapper)
                return
        await app(scope, receive, send_wrapper if scope["type"] == "http" else send)

    return with_headers
