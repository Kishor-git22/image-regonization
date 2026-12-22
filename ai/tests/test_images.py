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


AIC_LARGE = "https://www.artic.edu/iiif/2/abc/full/1686,/0/default.jpg"
AIC_SMALL = "https://www.artic.edu/iiif/2/abc/full/843,/0/default.jpg"


def routed(routes: dict[str, httpx.Response]) -> tuple[httpx.Client, list[str]]:
    asked: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if str(request.url) not in routes:
            raise AssertionError(f"unexpected request: {request.url}")
        return routes[str(request.url)]

    return httpx.Client(transport=httpx.MockTransport(handle)), asked


def test_a_redirect_to_the_smaller_image_on_the_same_host_is_followed(tmp_path):
    client, asked = routed({
        AIC_LARGE: httpx.Response(307, headers={"Location": AIC_SMALL}),
        AIC_SMALL: httpx.Response(200, content=jpeg()),
    })  # fmt: skip
    with client:
        assert download_image(client, AIC_LARGE, tmp_path / "1.jpg") is True
    assert asked == [AIC_LARGE, AIC_SMALL]
    assert (tmp_path / "1.jpg").read_bytes() == jpeg()


def test_a_relative_redirect_on_the_same_host_is_followed(tmp_path):
    client, asked = routed({
        AIC_LARGE: httpx.Response(307, headers={"Location": "/iiif/2/abc/full/843,/0/default.jpg"}),
        AIC_SMALL: httpx.Response(200, content=jpeg()),
    })  # fmt: skip
    with client:
        assert download_image(client, AIC_LARGE, tmp_path / "1.jpg") is True
    assert asked == [AIC_LARGE, AIC_SMALL]


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example/a.jpg",  # another host
        "http://www.artic.edu/iiif/2/abc/full/843,/0/default.jpg",  # not HTTPS
        "https://images.metmuseum.org.evil.example/a.jpg",  # a look-alike host
        "https://user@evil.example/a.jpg",
        "https://images.metmuseum.org/a.jpg",  # another allowed host: never another museum's image
        "https://www.artic.edu:8443/a.jpg",  # another port
        "https://u:p@www.artic.edu/a.jpg",  # a user name and password on the allowed host
        "//evil.example/a.jpg",  # protocol-relative
        "https://169.254.169.254/latest/meta-data/",  # an IP address
        "https://www.artic.edu./a.jpg",  # a trailing dot
        "https://evil.example\\@www.artic.edu/a.jpg",
    ],
)
def test_a_redirect_off_the_allowed_hosts_is_refused_without_following_it(tmp_path, location):
    client, asked = routed({AIC_LARGE: httpx.Response(307, headers={"Location": location})})
    with client, pytest.raises(httpx.HTTPStatusError):
        download_image(client, AIC_LARGE, tmp_path / "1.jpg")
    assert asked == [AIC_LARGE]
    assert list(tmp_path.iterdir()) == []


MET_MOVED = URL.replace("images.metmuseum.org", "images2.metmuseum.org")


def test_the_mets_redirect_to_its_second_image_host_is_followed(tmp_path):
    client, asked = routed({
        URL: httpx.Response(302, headers={"Location": MET_MOVED}),
        MET_MOVED: httpx.Response(200, content=jpeg()),
    })  # fmt: skip
    with client:
        assert download_image(client, URL, tmp_path / "1.jpg") is True
    assert asked == [URL, MET_MOVED]
    assert (tmp_path / "1.jpg").read_bytes() == jpeg()


@pytest.mark.parametrize(
    ("start", "location"),
    [
        (URL, URL.replace("images.", "images3.")),  # any other Met host
        (URL, URL.replace("images.", "www.")),
        (URL, MET_MOVED.replace("https:", "http:")),  # not HTTPS
        (URL, MET_MOVED.replace(".org/", ".org:8443/")),  # another port
        (URL, MET_MOVED.replace("https://", "https://u:p@")),
        (URL, MET_MOVED.replace(".org/", ".org.evil.example/")),  # a look-alike host
        (URL, MET_MOVED.replace("DP-1.jpg", "DP-2.jpg")),  # another artwork's image
        (URL, MET_MOVED + "?x=1"),
        (AIC_LARGE, MET_MOVED),  # another museum
    ],
)
def test_only_the_mets_exact_redirect_may_change_host(tmp_path, start, location):
    client, asked = routed({start: httpx.Response(302, headers={"Location": location})})
    with client, pytest.raises(httpx.HTTPStatusError):
        download_image(client, start, tmp_path / "1.jpg")
    assert asked == [start]
    assert list(tmp_path.iterdir()) == []


def test_the_mets_second_host_cannot_redirect_again_or_be_named_by_a_record(tmp_path):
    client, asked = routed({
        URL: httpx.Response(302, headers={"Location": MET_MOVED}),
        MET_MOVED: httpx.Response(302, headers={"Location": URL}),
    })  # fmt: skip
    with client, pytest.raises(httpx.HTTPStatusError):
        download_image(client, URL, tmp_path / "1.jpg")
    assert asked == [URL, MET_MOVED]
    with client_returning(httpx.Response(200, content=jpeg())) as client, pytest.raises(DownloadError, match="refused"):
        download_image(client, MET_MOVED, tmp_path / "1.jpg")
    assert list(tmp_path.iterdir()) == []


def test_a_second_redirect_is_refused(tmp_path):
    third = "https://www.artic.edu/iiif/2/abc/full/400,/0/default.jpg"
    client, asked = routed({
        AIC_LARGE: httpx.Response(307, headers={"Location": AIC_SMALL}),
        AIC_SMALL: httpx.Response(307, headers={"Location": third}),
    })  # fmt: skip
    with client, pytest.raises(httpx.HTTPStatusError):
        download_image(client, AIC_LARGE, tmp_path / "1.jpg")
    assert asked == [AIC_LARGE, AIC_SMALL]
    assert list(tmp_path.iterdir()) == []


def test_every_check_still_applies_after_a_redirect(tmp_path, monkeypatch):
    from helpers_ai import artwork, stamped
    from helpers_ai import jpeg as encode

    stamped_image = encode(stamped(artwork(1, (600, 843))))
    client, _ = routed({
        AIC_LARGE: httpx.Response(307, headers={"Location": AIC_SMALL}),
        AIC_SMALL: httpx.Response(200, content=stamped_image),
    })  # fmt: skip
    with client, pytest.raises(DownloadError, match="stamped"):
        download_image(client, AIC_LARGE, tmp_path / "1.jpg")
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", 100)
    client, _ = routed({
        AIC_LARGE: httpx.Response(307, headers={"Location": AIC_SMALL}),
        AIC_SMALL: httpx.Response(200, content=jpeg()),
    })  # fmt: skip
    with client, pytest.raises(DownloadError, match="larger than"):
        download_image(client, AIC_LARGE, tmp_path / "2.jpg")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_every_kind_of_same_host_redirect_is_followed_once(tmp_path, status):
    client, asked = routed({
        AIC_LARGE: httpx.Response(status, headers={"Location": AIC_SMALL}),
        AIC_SMALL: httpx.Response(200, content=jpeg()),
    })  # fmt: skip
    with client:
        assert download_image(client, AIC_LARGE, tmp_path / "1.jpg") is True
    assert asked == [AIC_LARGE, AIC_SMALL]


def test_a_malformed_redirect_fails_this_download_only(tmp_path):
    # httpx cannot even build the next request; that becomes a DownloadError the callers handle.
    client, _ = routed({AIC_LARGE: httpx.Response(307, headers={"Location": "javascript:alert(1)"})})
    with client, pytest.raises(DownloadError, match="invalid URL"):
        download_image(client, AIC_LARGE, tmp_path / "1.jpg")
    assert list(tmp_path.iterdir()) == []


def test_a_broken_redirect_address_is_refused_as_an_http_error(tmp_path):
    client, _ = routed({AIC_LARGE: httpx.Response(307, headers={"Location": "http://[bad/"})})
    with client, pytest.raises(httpx.HTTPStatusError):
        download_image(client, AIC_LARGE, tmp_path / "1.jpg")
    assert list(tmp_path.iterdir()) == []


def test_a_data_dump_cannot_be_redirected_to_an_image_host(tmp_path):
    dump = "https://artic-api-data.s3.amazonaws.com/artic-api-data.tar.bz2"
    client, asked = routed({dump: httpx.Response(307, headers={"Location": AIC_SMALL})})
    with client, pytest.raises(httpx.HTTPStatusError):
        images.fetch(client, dump, tmp_path / "dump.tar.bz2", frozenset({"artic-api-data.s3.amazonaws.com"}), 10**6)
    assert asked == [dump]
