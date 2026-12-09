"""Browser access (CORS) for the iPhone web scanner (#273): only the listed sites, no credentials."""

import pytest
from artlens_api.config import Settings, get_settings
from artlens_api.main import app
from conftest import test_settings as base_settings
from pydantic import ValidationError

SITE = "https://image-regonization.vercel.app"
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


def test_a_refusal_still_carries_the_header_so_the_page_can_show_it(client, allow_site):
    response = client.post("/v1/scan", headers={"Origin": SITE}, files={"image": ("a.jpg", b"x", "image/jpeg")})
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == SITE


def test_another_site_gets_no_access(client, allow_site):
    for origin in ("https://evil.example", f"{SITE}.evil.example", "http://image-regonization.vercel.app", "null"):
        response = client.options("/v1/scan", headers={"Origin": origin, **PREFLIGHT})
        assert response.headers.get("access-control-allow-origin") != origin
        assert "access-control-allow-origin" not in client.get("/status", headers={"Origin": origin}).headers


def test_only_the_scanners_headers_are_allowed(client, allow_site):
    response = client.options(
        "/v1/scan",
        headers={
            "Origin": SITE,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-health-token",
        },
    )
    assert response.status_code == 400
    response = client.options(
        "/v1/scan",
        headers={"Origin": SITE, "Access-Control-Request-Method": "DELETE", **{"Access-Control-Request-Headers": ""}},
    )
    assert response.status_code == 400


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
    ],
)
def test_only_exact_https_origins_are_accepted(value):
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(**base_settings().model_dump(exclude={"cors_origins"}), cors_origins=value)


def test_several_origins_are_read_from_one_comma_separated_value():
    settings = base_settings().model_copy(update={"cors_origins": f"{SITE}, https://example.org:8443"})
    assert settings.cors_origin_list == [SITE, "https://example.org:8443"]
    assert base_settings().cors_origin_list == []
