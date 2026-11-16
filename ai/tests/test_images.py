import io
from types import SimpleNamespace

import httpx
import pytest
from artlens_ai import images
from artlens_ai.images import DownloadError, download_image
from PIL import Image

URL = "https://images.metmuseum.org/CRDImages/ep/web-large/DP-1.jpg"


def jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), "teal").save(buffer, "JPEG")
    return buffer.getvalue()


def client_returning(response: httpx.Response) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda _: response))


def no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"unexpected request: {request.url}")


def test_image_is_saved(tmp_path):
    destination = tmp_path / "images" / "met" / "1.jpg"
    with client_returning(httpx.Response(200, content=jpeg())) as client:
        assert download_image(client, URL, destination) is True
    assert destination.read_bytes() == jpeg()
    assert list(destination.parent.iterdir()) == [destination]


def test_existing_image_is_skipped_without_a_request(tmp_path):
    destination = tmp_path / "1.jpg"
    destination.write_bytes(b"already here")
    with httpx.Client(transport=httpx.MockTransport(no_network)) as client:
        assert download_image(client, URL, destination) is False
    assert destination.read_bytes() == b"already here"


@pytest.mark.parametrize(
    "url",
    [
        "http://images.metmuseum.org/a.jpg",
        "https://evil.example/a.jpg",
        "https://images.metmuseum.org.evil.example/a.jpg",
        "https://images.metmuseum.org@evil.example/a.jpg",
        "https://127.0.0.1/a.jpg",
        "file:///etc/passwd",
    ],
)
def test_url_outside_the_allowed_hosts_is_refused_without_a_request(tmp_path, url):
    with httpx.Client(transport=httpx.MockTransport(no_network)) as client, pytest.raises(DownloadError):
        download_image(client, url, tmp_path / "1.jpg")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"<html>challenge page</html>"),
        httpx.Response(200, content=jpeg()[:200]),
    ],
)
def test_body_that_is_not_a_complete_jpeg_is_discarded(tmp_path, response):
    with client_returning(response) as client, pytest.raises(DownloadError):
        download_image(client, URL, tmp_path / "1.jpg")
    assert list(tmp_path.iterdir()) == []


def test_oversized_download_is_discarded(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", 100)
    with client_returning(httpx.Response(200, content=jpeg())) as client, pytest.raises(DownloadError):
        download_image(client, URL, tmp_path / "1.jpg")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "response",
    [httpx.Response(302, headers={"Location": "https://evil.example/a.jpg"}), httpx.Response(404), httpx.Response(503)],
)
def test_redirect_or_error_status_is_not_followed_or_saved(tmp_path, response):
    with client_returning(response) as client, pytest.raises(httpx.HTTPStatusError):
        download_image(client, URL, tmp_path / "1.jpg")
    assert list(tmp_path.iterdir()) == []


def test_a_very_large_image_is_stored_at_most_2000_pixels(tmp_path):
    buffer = io.BytesIO()
    Image.new("RGB", (4000, 3000), "teal").save(buffer, "JPEG")
    destination = tmp_path / "big.jpg"
    with client_returning(httpx.Response(200, content=buffer.getvalue())) as client:
        assert download_image(client, URL, destination) is True
    with Image.open(destination) as stored:
        assert stored.size == (2000, 1500)


def test_an_image_within_the_limit_is_stored_unchanged(tmp_path):
    destination = tmp_path / "small.jpg"
    with client_returning(httpx.Response(200, content=jpeg())) as client:
        download_image(client, URL, destination)
    assert destination.read_bytes() == jpeg()


def test_an_image_stamped_not_for_publication_is_refused_and_not_kept(tmp_path):
    from helpers_ai import artwork, stamped
    from helpers_ai import jpeg as encode

    destination = tmp_path / "images" / "aic" / "1.jpg"
    body = encode(stamped(artwork(1, (600, 843))))
    with client_returning(httpx.Response(200, content=body)) as client, pytest.raises(DownloadError, match="stamped"):
        download_image(client, URL, destination)
    assert list(destination.parent.iterdir()) == []


def test_the_same_image_without_the_stamp_is_kept(tmp_path):
    from helpers_ai import artwork
    from helpers_ai import jpeg as encode

    destination = tmp_path / "images" / "aic" / "1.jpg"
    with client_returning(httpx.Response(200, content=encode(artwork(1, (600, 843))))) as client:
        assert download_image(client, URL, destination) is True
    assert destination.exists()


class FakeClock:
    """Each read of the clock moves time on by `step` seconds, so no test really waits."""

    def __init__(self, step: float):
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def trickle(body: bytes, pieces: int = 10) -> httpx.Response:
    size = max(1, len(body) // pieces)
    return httpx.Response(200, content=iter([body[i : i + size] for i in range(0, len(body), size)]))


def test_a_download_that_runs_past_the_time_limit_is_stopped_and_leaves_no_file(tmp_path, monkeypatch):
    # 10 pieces, 30 s apart: past the 120 s limit long before the end.
    monkeypatch.setattr(images, "time", SimpleNamespace(monotonic=FakeClock(30)))
    destination = tmp_path / "images" / "met" / "1.jpg"
    with client_returning(trickle(jpeg())) as client, pytest.raises(DownloadError, match="took longer"):
        download_image(client, URL, destination)
    assert list(destination.parent.iterdir()) == []


def test_a_slow_download_that_finishes_within_the_limit_is_kept(tmp_path, monkeypatch):
    # 10 pieces, 5 s apart: about 55 s in all.
    monkeypatch.setattr(images, "time", SimpleNamespace(monotonic=FakeClock(5)))
    destination = tmp_path / "1.jpg"
    with client_returning(trickle(jpeg())) as client:
        assert download_image(client, URL, destination) is True
    assert destination.read_bytes() == jpeg()


def test_the_image_upgrade_keeps_the_old_image_when_the_larger_one_is_too_slow(tmp_path, monkeypatch):
    from artlens_ai import upgrade_images

    small = "https://www.artic.edu/iiif/2/abc/full/843,/0/default.jpg"
    target = tmp_path / "images" / "aic" / "1.jpg"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"the old image")
    monkeypatch.setattr(images, "time", SimpleNamespace(monotonic=FakeClock(60)))
    with client_returning(trickle(jpeg())) as client:
        kept = upgrade_images.upgrade_one(
            client, SimpleNamespace(data_dir=tmp_path), "aic:1", small, "images/aic/1.jpg"
        )
    assert kept is None
    assert target.read_bytes() == b"the old image"
    assert list(target.parent.iterdir()) == [target]


def test_a_large_data_dump_is_not_cut_off_by_the_image_time_limit(tmp_path, monkeypatch):
    # The museum data dumps download through the same fetch, and take minutes: no total limit there.
    monkeypatch.setattr(images, "time", SimpleNamespace(monotonic=FakeClock(60)))
    destination = tmp_path / "MetObjects.csv"
    body = b"id,title\n" * 1000
    with client_returning(trickle(body)) as client:
        assert images.fetch(client, URL, destination, images.IMAGE_HOSTS, len(body) + 1) is True
    assert destination.read_bytes() == body
