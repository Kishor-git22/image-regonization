"""The Mintlify API docs (api-docs/) match the API and can never send a reader's key anywhere."""

import json
from pathlib import Path

from artlens_api.main import app

ROOT = Path(__file__).resolve().parents[2]
API_DOCS = ROOT / "api-docs"


def load(name: str) -> dict:
    return json.loads((API_DOCS / name).read_text(encoding="utf-8"))


def test_the_committed_spec_matches_the_api():
    spec = load("openapi.json")
    servers = spec.pop("servers")
    assert spec == app.openapi(), "out of date: run `make api-docs` and commit api-docs/openapi.json"
    # The address the website itself uses, so the sample requests are real.
    assert [f"const API = '{server['url']}';" for server in servers] == [
        line
        for line in (ROOT / "website" / "team.js").read_text(encoding="utf-8").splitlines()
        if line.startswith("const API =")
    ]


def test_the_docs_never_send_requests():
    # "simple" has no request form. An interactive one goes through Mintlify's proxy, keys included.
    assert load("docs.json")["api"]["playground"] == {"display": "simple", "proxy": False}


def test_no_page_turns_the_request_form_back_on():
    pages = list(API_DOCS.rglob("*.mdx"))
    assert pages
    for page in pages:
        assert "playground:" not in page.read_text(encoding="utf-8"), page.name


def test_the_docs_ask_search_engines_not_to_index_them():
    assert load("docs.json")["seo"]["metatags"]["robots"] == "noindex, nofollow"
