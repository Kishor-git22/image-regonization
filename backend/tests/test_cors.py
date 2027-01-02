"""Browser access (CORS) for the website's dashboard and team pages: only the listed sites, no credentials."""

import pytest
from artlens_api.config import Settings, get_settings
from artlens_api.main import app
from conftest import test_settings as base_settings
from pydantic import ValidationError

SITE = "https://artlens.dev"
OLD_SITE = "https://image-regonization.vercel.app"  # forwards to SITE
PREFLIGHT = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-api-key"}


@pytest.fixture
def allow_site():
    app.dependency_overrides[get_settings] = lambda: base_settings().model_copy(update={"cors_origins": SITE})


def test_with_no_sites_listed_browsers_get_no_access(client):
    response = client.options("/v1/scan", headers={"Origin": SITE, **PREFLIGHT})
    assert "access-control-allow-origin" not in response.headers
    response = client.get("/status", headers={"Origin": SITE})
    assert "access-control-allow-origin" not in response.headers


def test_the_listed_site_may_call_the_api(client, allow_site):
    response = client.options("/v1/scan", headers={"Origin": SITE, **PREFLIGHT})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == SITE
    assert set(response.headers["access-control-allow-methods"].split(", ")) == {"GET", "POST"}
    assert response.headers["access-control-max-age"] == "600"
    assert "access-control-allow-credentials" not in response.headers


@pytest.mark.parametrize("site", [SITE, OLD_SITE])
def test_two_listed_sites_each_get_their_own_address_back(client, site):
    both = base_settings().model_copy(update={"cors_origins": f"{SITE},{OLD_SITE}"})
    app.dependency_overrides[get_settings] = lambda: both
    assert client.get("/status", headers={"Origin": site}).headers["access-control-allow-origin"] == site
    evil = client.get("/status", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers


def test_a_refusal_still_carries_the_header_so_the_page_can_show_it(client, allow_site):
    response = client.post("/v1/scan", headers={"Origin": SITE}, files={"image": ("a.jpg", b"x", "image/jpeg")})
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == SITE


def test_another_site_gets_no_access(client, allow_site):
    for origin in (
        "https://evil.example",
        f"{SITE}.evil.example",
        "http://artlens.dev",
        "https://www.artlens.dev",
        OLD_SITE,
        "null",
    ):
        response = client.options("/v1/scan", headers={"Origin": origin, **PREFLIGHT})
        assert response.headers.get("access-control-allow-origin") != origin
        assert "access-control-allow-origin" not in client.get("/status", headers={"Origin": origin}).headers


def test_only_the_listed_headers_are_allowed(client, allow_site):
    """A preflight asking for anything else fails (400), so the browser never sends the request.
    Each case has exactly one thing wrong."""
    wrong_header = client.options(
        "/v1/scan",
        headers={
            "Origin": SITE,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-health-token",
        },
    )
    assert wrong_header.status_code == 400
    assert "x-health-token" not in wrong_header.headers["access-control-allow-headers"].lower()
    wrong_method = client.options(
        "/v1/scan", headers={"Origin": SITE, **PREFLIGHT, "Access-Control-Request-Method": "DELETE"}
    )
    assert wrong_method.status_code == 400
    assert "DELETE" not in wrong_method.headers["access-control-allow-methods"]


def two_sites(other: str = "https://example.org:8443"):
    app.dependency_overrides[get_settings] = lambda: Settings(
        **base_settings().model_dump(exclude={"cors_origins"}), cors_origins=f" {SITE} , {other},"
    )


def test_each_listed_site_gets_its_own_answer_and_a_changed_list_takes_effect(client):
    two_sites()
    for origin in (SITE, "https://example.org:8443"):
        response = client.options("/v1/scan", headers={"Origin": origin, **PREFLIGHT})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
    third = client.options("/v1/scan", headers={"Origin": "https://third.example", **PREFLIGHT})
    assert "access-control-allow-origin" not in third.headers

    two_sites(other="https://third.example")  # the list changes: no stale answer for the old one
    assert client.options("/v1/scan", headers={"Origin": "https://third.example", **PREFLIGHT}).status_code == 200
    old = client.options("/v1/scan", headers={"Origin": "https://example.org:8443", **PREFLIGHT})
    assert "access-control-allow-origin" not in old.headers


def with_origins(value: str) -> Settings:
    return Settings(**base_settings().model_dump(exclude={"cors_origins"}), cors_origins=value)


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "http://example.org",
        "https://example.org/",
        "https://example.org/path",
        "example.org",
        "https://*.example.org",
        "https://example.org:99999",
        "https://example.org:0",
        "https://Example.org",  # browsers send hosts in lowercase
        "https://example",
        "https://-a.org",
    ],
)
def test_only_exact_https_origins_are_accepted(value):
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        with_origins(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://a.b", ["https://a.b"]),
        ("https://example.org:1", ["https://example.org:1"]),
        ("https://example.org:65535", ["https://example.org:65535"]),
        (f" {SITE} , https://example.org:8443", [SITE, "https://example.org:8443"]),
        ("", []),
        ("https://a.b,", ["https://a.b"]),
        (" , ", []),
    ],
)
def test_valid_origin_lists_are_accepted_and_read(value, expected):
    assert with_origins(value).cors_origin_list == expected
