"""The Mintlify API docs (api-docs/) match the API and can never send a reader's key anywhere."""

import json
import re
from pathlib import Path

from artlens_api.main import app

ROOT = Path(__file__).resolve().parents[2]
API_DOCS = ROOT / "api-docs"
# What a key looks like: 43 characters of URL-safe base64, with capitals, small letters and digits.
REAL_KEY = re.compile(r"(?<![\w-])(?=[\w-]*[A-Z])(?=[\w-]*[a-z])(?=[\w-]*\d)[A-Za-z0-9_-]{43}(?![\w-])")
NO_KEY = {"/health", "/status", "/status/scans", "/live", "/updates", "/v1/register"}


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


def operations() -> list[tuple[str, dict]]:
    return [(path, operation) for path, item in load("openapi.json")["paths"].items() for operation in item.values()]


def test_every_endpoint_is_described():
    assert len(operations()) == 24
    for path, operation in operations():
        assert operation["summary"] and operation["tags"], path
        assert len(operation.get("description", "")) > 40, path
        for parameter in operation.get("parameters", []):
            assert parameter.get("description"), f"{path}: {parameter['name']}"


def test_every_endpoint_that_needs_a_key_says_how_it_is_refused():
    for path, operation in operations():
        if path not in NO_KEY:
            assert {"401", "429", "503"} <= set(operation["responses"]), path


def test_every_sample_request_carries_its_key_header():
    # Mintlify builds the sample from the security scheme: without one, a copied sample answers 401.
    schemes = load("openapi.json")["components"]["securitySchemes"]
    assert {name: (s["type"], s["in"], s["name"]) for name, s in schemes.items()} == {
        "ScanKey": ("apiKey", "header", "X-API-Key"),
        "TeamKey": ("apiKey", "header", "X-Team-Key"),
        "ResultsKey": ("apiKey", "header", "X-Results-Key"),
    }
    for path, operation in operations():
        scheme = "TeamKey" if path.startswith("/v1/team/") else "ResultsKey" if path == "/v1/results" else "ScanKey"
        needed = [] if path in NO_KEY else [{scheme: []}]
        assert operation.get("security", []) == needed, path
    [sample] = load("openapi.json")["paths"]["/v1/register"]["post"]["x-codeSamples"]
    assert "X-Install-Id: " in sample["source"]


def test_the_menu_lists_every_page():
    groups = load("docs.json")["navigation"]["groups"]
    listed = [page for group in groups for page in group.get("pages", [])]
    assert sorted(listed) == sorted(page.stem for page in API_DOCS.glob("*.mdx"))


def test_the_pages_use_the_same_address_as_the_spec():
    server = load("openapi.json")["servers"][0]["url"]
    text = "\n".join(page.read_text("utf-8") for page in API_DOCS.rglob("*.mdx"))
    assert re.findall(r'ARTLENS_API="([^"]*)"', text) == [server]
    assert text.count(server) == 1, "write $ARTLENS_API, not the address"
    assert set(re.findall(r"https://[\w.-]+instabox\.tech", text)) <= {server}, "an old address"
    # Every sample request goes to that value, so none can name another server.
    requests = re.findall(r"^ *curl\b.*", text, re.MULTILINE)
    assert requests
    for request in requests:
        assert re.search(r' "\$ARTLENS_API/', request) and "://" not in request, request


def test_no_page_holds_a_real_key():
    assert REAL_KEY.search("X-API-Key: " + "aB3" + "x" * 40)  # the pattern does catch one
    for file in [*API_DOCS.rglob("*.mdx"), API_DOCS / "openapi.json"]:
        assert not REAL_KEY.search(file.read_text(encoding="utf-8")), file.name
