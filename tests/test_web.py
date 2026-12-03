"""Tests for the web interface: the JSON API over the search contract, and safety rules for the page.

No cluster and no extra packages: the ASGI app is called directly.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from pathlib import Path
from urllib.parse import urlencode

import pytest

pytest.importorskip("starlette")

from scholarsearch.models import Filters, Hit, SearchResponse  # noqa: E402
from scholarsearch.web import server  # noqa: E402

STATIC = server.STATIC


def call(app, path, params=None, headers=None):
    """One GET request against an ASGI app: (status, headers, body bytes)."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": path, "raw_path": path.encode(), "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
             "query_string": urlencode(params or [], doseq=True).encode(),
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}
    sent = []

    async def run():
        requested = False

        async def receive():
            nonlocal requested
            if not requested:
                requested = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.Event().wait()  # like a real client that stays connected until the answer is complete

        async def send(message):
            sent.append(message)

        await asyncio.wait_for(app(scope, receive, send), timeout=10)

    asyncio.run(run())
    headers = {k.decode().lower(): v.decode() for k, v in sent[0]["headers"]}
    return sent[0]["status"], headers, b"".join(m.get("body", b"") for m in sent[1:])


def get_json(app, path, params=None):
    status, _headers, body = call(app, path, params)
    return status, json.loads(body)


def hits(n, start=1):
    return [Hit(arxiv_id=f"2401.{i:05d}", score=1.0, title=f"paper {i}", authors=["Ada Lovelace"], year=2024,
                primary_category="cs.LG", snippet="a <em>match</em>") for i in range(start, start + n)]


def response(n, total=None, facets=None):
    return SearchResponse(hits=hits(n), total=n if total is None else total, took_ms=12.4, facets=facets)


@pytest.fixture
def recorded(monkeypatch):
    """A fake contract that records how search() was called and returns what was asked for."""
    calls = []

    def fake_search(es, q, mode, filters, size=10):
        calls.append({"q": q, "mode": mode, "filters": filters, "size": size})
        return response(size, total=55, facets={"groups": [("cs", 40)], "year": [("2024", 40)]})

    monkeypatch.setattr(server, "search", fake_search)
    return calls


@pytest.fixture
def app():
    return server.create_app(es_factory=lambda: type("ES", (), {"ping": lambda self: True})())


# ---------------------------------------------------------------- pagination (pure)

def test_a_page_is_the_last_ten_of_what_was_asked_for():
    assert [server.request_size(p) for p in (1, 2, 10)] == [11, 21, 100]
    page = server.page_payload(response(21, total=55), "keyword", 2)
    assert [h["title"] for h in page["hits"]] == [f"paper {i}" for i in range(11, 21)]
    assert page["total_pages"] == 6 and page["has_next"] is True and page["total_label"] == "55 matches"


def test_keyword_paging_stops_at_one_hundred_results():
    page = server.page_payload(response(100, total=10_000), "keyword", 10)
    assert len(page["hits"]) == 10 and page["total_pages"] == 10 and page["has_next"] is False
    assert page["total_label"] == "10,000+ matches"       # the cluster stops counting there
    assert server.page_payload(response(1, total=1), "keyword", 1)["total_label"] == "1 match"


def test_vector_pages_are_only_known_one_ahead():
    more = server.page_payload(response(11), "vector", 1)
    assert more["has_next"] and more["total_pages"] == 2 and more["pages_exact"] is False
    last = server.page_payload(response(7), "vector", 1)
    assert not last["has_next"] and last["total_pages"] == 1 and last["pages_exact"] is True
    assert last["total_label"] == "Closest papers by meaning"    # kNN has no match count
    assert server.page_payload(response(0), "vector", 1)["total_pages"] == 0


def test_hybrid_pages_follow_the_fused_total():
    assert server.page_payload(response(11, total=92), "hybrid", 1)["total_pages"] == 10
    assert server.page_payload(response(11, total=15), "hybrid", 1)["total_pages"] == 2


# ---------------------------------------------------------------- API

def test_search_passes_page_mode_and_filters_to_the_contract(app, recorded):
    status, body = get_json(app, "/api/search", [("q", " bert "), ("mode", "hybrid"), ("page", "3"),
                                                 ("group", "cs"), ("group", "math"), ("category", "cs.LG"),
                                                 ("author", "Yoshua Bengio"), ("year_from", "2020"),
                                                 ("year_to", "2024"), ("only_embedded", "1")])
    assert status == 200
    assert recorded == [{"q": "bert", "mode": "hybrid", "size": 100, "filters": Filters(
        groups=["cs", "math"], categories=["cs.LG"], year_from=2020, year_to=2024,
        authors=["Yoshua Bengio"], only_embedded=True)}]
    assert body["page"] == 3 and len(body["hits"]) == 10 and body["facets"]["groups"] == [{"key": "cs", "count": 40}]


@pytest.mark.parametrize("params, message", [
    ([], "q is required"),
    ([("q", "x" * 501)], "longer than"),
    ([("q", "a"), ("mode", "magic")], "mode must be"),
    ([("q", "a"), ("page", "11")], "page must be"),
    ([("q", "a"), ("page", "0")], "page must be"),
    ([("q", "a"), ("group", "astrology")], "unknown group"),
    ([("q", "a"), ("category", "cs.LG' OR 1")], "category must"),
    ([("q", "a"), ("year_from", "soon")], "must be a year"),
    ([("q", "a"), ("year_from", "2024"), ("year_to", "2020")], "after year_to"),
])
def test_bad_parameters_are_refused_with_a_reason(app, recorded, params, message):
    status, body = get_json(app, "/api/search", params)
    assert status == 400 and message in body["message"]
    assert recorded == []                                   # nothing reached the cluster


def test_cluster_errors_do_not_leak_details(app, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("https://elastic:secret@localhost:9200 refused")

    monkeypatch.setattr(server, "search", boom)
    status, body = get_json(app, "/api/search", [("q", "bert")])
    assert status == 502 and body["error"] == "unavailable" and "secret" not in json.dumps(body)


def test_suggest_related_and_trends(app, monkeypatch):
    asked = []
    monkeypatch.setattr(server, "suggest", lambda es, q, size=5, filters=None: asked.append(q) or [])
    assert get_json(app, "/api/suggest", [("q", "a")]) == (200, {"suggestions": []}) and asked == []
    assert get_json(app, "/api/suggest", [("q", "att")])[0] == 200 and asked == ["att"]

    monkeypatch.setattr(server, "related", lambda es, arxiv_id, size=10: response(3))
    assert len(get_json(app, "/api/related/2401.00001")[1]["hits"]) == 3
    assert get_json(app, "/api/related/hep-th/9901001")[0] == 200          # old-style ids have a slash
    for bad in ("../../etc/passwd", "2401.1", "abc"):
        assert get_json(app, f"/api/related/{bad}")[0] == 400

    monkeypatch.setattr(server, "trends", lambda es, filters=None, by="groups", top=8: {
        "years": [2024], "total": [5], "series": {"cs": [5]}})
    assert get_json(app, "/api/trends", [("by", "primary_category")])[1]["series"] == {"cs": [5]}
    assert get_json(app, "/api/trends", [("by", "categories")])[0] == 400  # not part of the contract


def test_options_never_fail_and_categories_are_cached(app, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("busy")

    monkeypatch.setattr(server, "trends", boom)
    status, body = get_json(app, "/api/options")
    assert status == 200 and len(body["groups"]) == 8 and body["categories"] == []

    calls = []
    monkeypatch.setattr(server, "trends", lambda es, **k: calls.append(k["by"]) or {"series": {"cs.LG": [], "cs.CV": []}})
    assert get_json(app, "/api/options")[1]["categories"] == ["cs.LG", "cs.CV"]
    get_json(app, "/api/options")
    assert calls == ["primary_category"]                    # asked once, then served from memory


def test_health(app):
    assert get_json(app, "/api/health") == (200, {"ok": True})


def test_a_hybrid_page_flip_and_a_repeat_do_not_search_again(app, recorded):
    for page in ("1", "2", "3", "1"):
        assert get_json(app, "/api/search", [("q", "bert"), ("mode", "hybrid"), ("page", page)])[0] == 200
    assert [c["size"] for c in recorded] == [100]                       # one search serves every page
    get_json(app, "/api/search", [("q", "bert"), ("page", "1")])
    get_json(app, "/api/search", [("q", "bert"), ("page", "2")])        # keyword asks only as far as the page
    get_json(app, "/api/search", [("q", "bert"), ("page", "2")])
    assert [c["size"] for c in recorded] == [100, 11, 21]
    get_json(app, "/api/search", [("q", "bert"), ("page", "1"), ("group", "cs")])   # other filters, other answer
    assert len(recorded) == 4


def test_recent_results_expire_and_stay_small():
    now = [0.0]
    cache, calls = server.RecentResults(ttl_s=10, entries=2, clock=lambda: now[0]), []
    ask = lambda key: cache.get_or_compute((key,), lambda: calls.append(key) or key)
    assert [ask("a"), ask("a"), ask("b"), ask("c"), ask("a")] == ["a", "a", "b", "c", "a"]
    assert calls == ["a", "b", "c", "a"]                                  # "a" was evicted by "b" and "c"
    now[0] = 11
    ask("a")
    assert calls[-1] == "a" and len(calls) == 5                           # too old: asked again


def test_a_password_protects_the_page_the_assets_and_the_api(recorded):
    protected = server.create_app(es_factory=lambda: None, password="s3cret-test-value")
    basic = lambda user, pw: {"authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}
    for path in ("/", "/static/app.js", "/api/search", "/api/health"):
        for headers in (None, basic("scholar", "wrong"), basic("someone", "s3cret-test-value"),
                        {"authorization": "Bearer s3cret-test-value"}, {"authorization": "Basic !!!"}):
            status, out, body = call(protected, path, [("q", "bert")], headers)
            assert status == 401 and out["www-authenticate"].startswith("Basic"), (path, headers)
            assert b"ScholarSearch" in body and "content-security-policy" in out
    assert recorded == []                                           # nothing reached the cluster
    assert call(protected, "/", headers=basic("scholar", "s3cret-test-value"))[0] == 200
    assert call(protected, "/api/search", [("q", "bert")], basic("scholar", "s3cret-test-value"))[0] == 200


def test_a_password_is_generated_once_and_kept(tmp_path, monkeypatch):
    from scholarsearch.web.__main__ import load_password

    monkeypatch.delenv("WEB_PASSWORD", raising=False)
    path = tmp_path / "pw.txt"
    first = load_password(path)
    assert len(first) >= 20 and load_password(path) == first
    monkeypatch.setenv("WEB_PASSWORD", "from-environment")
    assert load_password(path) == "from-environment"


# ---------------------------------------------------------------- page and safety rules

def test_page_and_assets_are_served_with_security_headers(app):
    status, headers, body = call(app, "/")
    assert status == 200 and b"ScholarSearch" in body
    assert "default-src 'self'" in headers["content-security-policy"] and headers["x-content-type-options"] == "nosniff"
    for asset in ("app.js", "styles.css"):
        assert call(app, f"/static/{asset}")[0] == 200


def test_the_page_loads_nothing_from_other_sites():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.findall(r'(?:src|href)="(?!/|#|data:)([^"]+)"', html) == []
    assert "<script>" not in html and " style=" not in html          # the content security policy forbids inline code
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert "@import" not in css and "url(http" not in css


def test_index_text_is_never_inserted_as_html():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert forbidden not in js, forbidden


def test_the_server_only_uses_the_search_contract():
    source = Path(server.__file__).read_text(encoding="utf-8")
    assert ".search(index" not in source and "es().search(" not in source and "msearch" not in source
