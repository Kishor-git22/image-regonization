"""Reduced result images (`?w=`), and the switch that turns them off."""

import io

import pytest
from artlens_api import main, thumbnails
from artlens_api.config import get_settings
from conftest import test_settings
from helpers_api import make_image
from PIL import Image


class _Row:
    def __init__(self, path):
        self.path = path

    def execute(self, *_):
        return self

    def fetchone(self):
        return (self.path,)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def stored(clients, monkeypatch):
    """A 1600x1000 image stored for met:1."""
    path = clients["ai"].data_dir / "images" / "met" / "1.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(make_image(size=(1600, 1000)))
    monkeypatch.setattr(main, "catalog_connection", lambda settings: _Row("images/met/1.jpg"))
    return path


def size_of(content: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(content)) as image:
        return image.size


@pytest.mark.parametrize(("width", "expected"), [(300, (300, 188)), (600, (600, 375)), (1200, (1200, 750))])
def test_an_allowed_width_returns_a_smaller_jpeg(client, auth, stored, width, expected):
    response = client.get(f"/v1/artworks/met:1/image?w={width}", headers=auth)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert size_of(response.content) == expected
    assert len(response.content) < stored.stat().st_size or width == 1200


def test_without_a_width_the_original_is_served(client, auth, stored):
    response = client.get("/v1/artworks/met:1/image", headers=auth)
    assert response.content == stored.read_bytes()


@pytest.mark.parametrize("width", ["100", "601", "99999", "-1", "abc"])
def test_any_other_width_is_refused(client, auth, stored, width):
    assert client.get(f"/v1/artworks/met:1/image?w={width}", headers=auth).status_code == 422


def test_a_small_original_is_never_enlarged(client, auth, clients, monkeypatch):
    path = clients["ai"].data_dir / "images" / "met" / "2.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(make_image(size=(200, 120)))
    monkeypatch.setattr(main, "catalog_connection", lambda settings: _Row("images/met/2.jpg"))
    response = client.get("/v1/artworks/met:2/image?w=600", headers=auth)
    assert size_of(response.content) == (200, 120)


def test_the_key_is_still_required(client, stored):
    assert client.get("/v1/artworks/met:1/image?w=300").status_code == 401


def test_switched_off_the_width_is_ignored_and_the_original_served(client, auth, stored):
    main.app.dependency_overrides[get_settings] = lambda: test_settings().model_copy(
        update={"small_images_enabled": False}
    )
    response = client.get("/v1/artworks/met:1/image?w=300", headers=auth)
    assert response.status_code == 200
    assert response.content == stored.read_bytes()
    # Off means off: not even a bad width is checked.
    assert client.get("/v1/artworks/met:1/image?w=7", headers=auth).status_code == 200


def test_the_switch_reads_from_the_environment(monkeypatch):
    monkeypatch.setenv("SMALL_IMAGES_ENABLED", "false")
    from artlens_api.config import Settings

    settings = Settings(
        _env_file=None,
        postgres_user="u",
        postgres_password="p",
        postgres_db="d",
        api_postgres_password="a",
        valkey_password="v",
        valkey_api_password="w",
    )
    assert settings.small_images_enabled is False


def test_a_replaced_image_is_not_served_from_the_cache(tmp_path):
    path = tmp_path / "a.jpg"
    path.write_bytes(make_image(size=(800, 800)))
    first = thumbnails.resized_jpeg(path, 300)
    path.write_bytes(make_image(size=(900, 300)))
    import os

    os.utime(path, ns=(1, 1))
    assert size_of(thumbnails.resized_jpeg(path, 300)) == (300, 100)
    assert size_of(first) == (300, 300)


def test_the_module_refuses_a_width_outside_the_list(tmp_path):
    path = tmp_path / "a.jpg"
    path.write_bytes(make_image())
    with pytest.raises(ValueError, match="width"):
        thumbnails.resized_jpeg(path, 512)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_jpeg_and_png_originals_are_resized(fmt, tmp_path):
    path = tmp_path / "art"
    path.write_bytes(make_image(fmt, (800, 400)))
    thumbnails._resize.cache_clear()
    assert size_of(thumbnails.resized_jpeg(path, 300)) == (300, 150)


@pytest.mark.parametrize("fmt", ["GIF", "BMP", "TIFF"])
def test_a_stored_file_in_another_format_is_never_decoded(fmt, tmp_path):
    from PIL import UnidentifiedImageError

    path = tmp_path / "art"
    buffer = io.BytesIO()
    Image.new("RGB", (800, 400), "teal").save(buffer, fmt)
    path.write_bytes(buffer.getvalue())
    thumbnails._resize.cache_clear()
    with pytest.raises(UnidentifiedImageError):
        thumbnails.resized_jpeg(path, 300)
