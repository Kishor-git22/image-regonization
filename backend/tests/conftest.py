import io

import pytest
from artlens_api.config import Settings, get_settings
from artlens_api.main import app
from fastapi.testclient import TestClient
from PIL import Image

TEST_API_KEY = "t" * 32


def test_settings() -> Settings:
    return Settings(
        _env_file=None,
        api_key=TEST_API_KEY,
        postgres_user="user",
        postgres_password="password",
        postgres_db="db",
        valkey_password="password",
    )


@pytest.fixture
def client():
    app.dependency_overrides[get_settings] = test_settings
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.fixture
def auth():
    return {"X-API-Key": TEST_API_KEY}


def make_image(fmt: str = "JPEG", size: tuple[int, int] = (256, 256)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "teal").save(buffer, fmt)
    return buffer.getvalue()
