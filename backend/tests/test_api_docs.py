"""The Mintlify API docs (api-docs/) match the API and can never send a reader's key anywhere."""

import json
from pathlib import Path

from artlens_api.main import app

API_DOCS = Path(__file__).resolve().parents[2] / "api-docs"


def load(name: str) -> dict:
    return json.loads((API_DOCS / name).read_text(encoding="utf-8"))


def test_the_committed_spec_matches_the_api():
    assert load("openapi.json") == app.openapi(), "out of date: run `make api-docs` and commit api-docs/openapi.json"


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
