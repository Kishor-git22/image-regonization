"""Replacing stored museum images with the larger versions close-ups need."""

import io
import json
import os

import httpx
import pytest
from artlens_ai import upgrade_images as upgrade
from PIL import Image

integration = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

AIC_SMALL = "https://www.artic.edu/iiif/2/abc/full/843,/0/default.jpg"
AIC_LARGE = "https://www.artic.edu/iiif/2/abc/full/1686,/0/default.jpg"
MET_FULL = "https://images.metmuseum.org/CRDImages/ep/original/DP-1.jpg"


def jpeg(size=(1686, 1200)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "teal").save(buffer, "JPEG")
    return buffer.getvalue()


def client(routes: dict[str, httpx.Response]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url not in routes:
            raise AssertionError(f"unexpected request: {url}")
        return routes[url]

    return httpx.Client(transport=httpx.MockTransport(handle))


def met_record(**changes) -> httpx.Response:
    return httpx.Response(200, content=json.dumps({"isPublicDomain": True, "primaryImage": MET_FULL} | changes))


def test_an_art_institute_image_is_asked_for_at_1686():
    with client({}) as c:
        assert upgrade.larger_url(c, "aic:1", AIC_SMALL) == AIC_LARGE


def test_an_already_large_art_institute_image_is_left_alone():
    with client({}) as c:
        assert upgrade.larger_url(c, "aic:1", AIC_LARGE) is None


def test_the_met_full_image_is_used_only_while_the_work_is_public_domain():
    met_api = upgrade.OBJECT_URL.format("2")
    with client({met_api: met_record()}) as c:
        assert upgrade.larger_url(c, "met:2", "https://images.metmuseum.org/small.jpg") == MET_FULL
    with client({met_api: met_record(isPublicDomain=False)}) as c:
        assert upgrade.larger_url(c, "met:2", "x") is None
    with client({met_api: met_record(primaryImage="")}) as c:
        assert upgrade.larger_url(c, "met:2", "x") is None
    with client({met_api: httpx.Response(404)}) as c:
        assert upgrade.larger_url(c, "met:2", "x") is None


def test_a_gallery_upload_is_never_touched():
    with client({}) as c:
        assert upgrade.larger_url(c, "gallery:abc", "anything") is None


def _settings(tmp_path):
    return type("S", (), {"data_dir": tmp_path})()


def test_the_larger_image_replaces_the_old_one(tmp_path):
    target = tmp_path / "images" / "aic" / "1.jpg"
    target.parent.mkdir(parents=True)
    target.write_bytes(jpeg((843, 600)))
    with client({AIC_LARGE: httpx.Response(200, content=jpeg())}) as c:
        assert upgrade.upgrade_one(c, _settings(tmp_path), "aic:1", AIC_SMALL, "images/aic/1.jpg") == AIC_LARGE
    with Image.open(target) as stored:
        assert stored.size == (1686, 1200)
    assert list(target.parent.iterdir()) == [target]  # no leftover download


@pytest.mark.parametrize("response", [httpx.Response(403), httpx.Response(200, content=b"not a jpeg")])
def test_a_refused_or_broken_download_keeps_the_old_image(tmp_path, response):
    target = tmp_path / "images" / "aic" / "1.jpg"
    target.parent.mkdir(parents=True)
    old = jpeg((843, 600))
    target.write_bytes(old)
    with client({AIC_LARGE: response}) as c:
        assert upgrade.upgrade_one(c, _settings(tmp_path), "aic:1", AIC_SMALL, "images/aic/1.jpg") is None
    assert target.read_bytes() == old
    assert list(target.parent.iterdir()) == [target]


@integration
def test_a_run_upgrades_records_progress_and_resumes(tmp_path):
    from artlens_ai.catalog import Artwork, upsert
    from artlens_ai.db import connect, migrate
    from artlens_ai.settings import Settings

    real = Settings()
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute("DROP DATABASE IF EXISTS artlens_upgrade_test WITH (FORCE)")
        admin.execute("CREATE DATABASE artlens_upgrade_test")
    settings = Settings(postgres_db="artlens_upgrade_test", data_dir=tmp_path)
    try:
        with connect(settings) as connection:
            migrate(connection)
            for n in (1, 2):
                upsert(
                    connection,
                    Artwork(source="aic", source_id=str(n), title="t", source_url="https://x",
                            image_url=AIC_SMALL.replace("abc", str(n)), licence="CC0"),
                )  # fmt: skip
                connection.execute(
                    "UPDATE artworks SET image_path = %s WHERE id = %s", (f"images/aic/{n}.jpg", f"aic:{n}")
                )
                (tmp_path / "images" / "aic").mkdir(parents=True, exist_ok=True)
                (tmp_path / "images" / "aic" / f"{n}.jpg").write_bytes(jpeg((843, 600)))
            connection.commit()
        routes = {
            AIC_LARGE.replace("abc", "1"): httpx.Response(200, content=jpeg()),
            AIC_LARGE.replace("abc", "2"): httpx.Response(403),
        }
        with client(routes) as c:
            assert upgrade.run(settings, c, delay=0) == {"upgraded": 1, "kept": 1, "skipped": 0}
        with connect(settings) as connection:
            urls = dict(connection.execute("SELECT id, image_url FROM artworks").fetchall())
        assert urls["aic:1"] == AIC_LARGE.replace("abc", "1")
        assert urls["aic:2"] == AIC_SMALL.replace("abc", "2")  # kept, still the small one
        with client({}) as c:  # a second run asks for nothing
            assert upgrade.run(settings, c, delay=0) == {"upgraded": 0, "kept": 0, "skipped": 2}
    finally:
        with connect(real) as admin:
            admin.autocommit = True
            admin.execute("DROP DATABASE IF EXISTS artlens_upgrade_test WITH (FORCE)")
