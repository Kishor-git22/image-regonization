import pytest
from artlens_api import main
from artlens_api.main import MAX_UPLOAD_BYTES
from helpers_api import make_image

pytestmark = pytest.mark.usefixtures("no_match")


def post(client, headers, data=None, content=None, **form):
    files = {"image": ("photo.jpg", make_image() if content is None else content)}
    return client.post("/v1/scan", headers=headers, files=files, data=data or form)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_valid_image_returns_no_match(client, auth, fmt):
    response = post(client, auth, content=make_image(fmt))
    assert response.status_code == 200
    assert response.json() == {
        "status": "no_match",
        "confidence": 0.0,
        "artwork": None,
        "artist": None,
        "match_region": None,
        "match_area": None,
        "candidates": [],
        "about": None,
        "duplicates": [],
        "nearest": None,
    }


def test_valid_hint_is_accepted(client, auth):
    assert post(client, auth, hint="signature").status_code == 200


def test_unknown_hint_is_rejected(client, auth):
    assert post(client, auth, hint="sideways").status_code == 422


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}, {"X-API-Key": ""}])
def test_missing_or_wrong_api_key_is_rejected(client, headers):
    response = post(client, headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid or missing API key"}


def test_missing_image_field_is_rejected(client, auth):
    assert client.post("/v1/scan", headers=auth, data={"hint": "full"}).status_code == 422


def test_file_just_over_the_limit_is_rejected_by_the_handler(client, auth):
    content = make_image() + b"\0" * MAX_UPLOAD_BYTES
    assert post(client, auth, content=content[: MAX_UPLOAD_BYTES + 1]).status_code == 413


def test_declared_oversized_body_is_rejected_before_parsing(client, auth, monkeypatch):
    def fail(_):
        raise AssertionError("the body must not reach the handler")

    monkeypatch.setattr(main, "read_image", fail)
    assert post(client, auth, content=b"\0" * (MAX_UPLOAD_BYTES + 200_000)).status_code == 413


@pytest.mark.parametrize("content", [b"GIF89a" + b"\0" * 100, b"<html>not an image</html>", b""])
def test_non_jpeg_png_is_rejected(client, auth, content):
    assert post(client, auth, content=content).status_code == 415


def test_jpeg_magic_with_garbage_is_rejected(client, auth):
    response = post(client, auth, content=b"\xff\xd8\xff" + b"garbage" * 50)
    assert response.status_code == 422
    assert response.json() == {"detail": "Image could not be decoded"}


def test_truncated_image_is_rejected(client, auth):
    image = make_image(size=(512, 512))
    assert post(client, auth, content=image[: len(image) // 2]).status_code == 422


@pytest.mark.parametrize("size", [(32, 256), (256, 8001)])
def test_out_of_range_dimensions_are_rejected(client, auth, size):
    assert post(client, auth, content=make_image("PNG", size)).status_code == 422


def test_unexpected_error_does_not_leak_details(client, auth, monkeypatch):
    def explode(_):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(main, "read_image", explode)
    response = post(client, auth)
    assert response.status_code == 500
    assert "secret internal detail" not in response.text
    assert "Traceback" not in response.text


# Resource limits (#164).


def test_an_image_with_too_many_pixels_is_refused_before_decoding(client, auth, monkeypatch):
    # 6000 x 5000 = 30 MP: each side is within 64-8000 px, the total is over the cap.
    # A small cap and a small image exercise the check cheaply; the real cap is tested below.
    monkeypatch.setattr(main, "MAX_PIXELS", 10_000)
    image = make_image("PNG", (200, 200))
    decoded = []
    original_load = main.Image.Image.load
    monkeypatch.setattr(main.Image.Image, "load", lambda self: decoded.append(1) or original_load(self))
    response = post(client, auth, content=image)
    assert response.status_code == 422
    assert response.json()["detail"] == "Image has too many pixels"
    assert decoded == []  # refused from the header, never fully decoded


@pytest.mark.parametrize(("size", "status"), [((100, 100), 200), ((101, 100), 422)])
def test_the_pixel_cap_boundary(client, auth, monkeypatch, size, status):
    monkeypatch.setattr(main, "MAX_PIXELS", 10_000)  # small, so CI never decodes a 25 MP image
    response = post(client, auth, content=make_image("PNG", size))
    assert response.status_code == status


def test_when_every_decode_slot_is_busy_a_scan_gets_503_to_retry(client, auth, monkeypatch):
    monkeypatch.setattr(main, "DECODE_WAIT_SECONDS", 0.05)
    held = [main._decode_slots.acquire(timeout=1) for _ in range(main.MAX_CONCURRENT_DECODES)]
    try:
        response = post(client, auth)
    finally:
        for _ in held:
            main._decode_slots.release()
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"  # whole seconds, as HTTP requires
    assert response.json()["detail"] == "Server busy, try again shortly"


def test_a_failed_scan_gives_its_decode_slot_back(client, auth):
    for _ in range(main.MAX_CONCURRENT_DECODES + 2):
        assert post(client, auth, content=b"not an image").status_code == 415
    # Every slot is free again: all of them can be taken at once without waiting.
    held = [main._decode_slots.acquire(blocking=False) for _ in range(main.MAX_CONCURRENT_DECODES)]
    for ok in held:
        if ok:
            main._decode_slots.release()
    assert all(held)


def _all_free(slots, count) -> bool:
    taken = [slots.acquire(blocking=False) for _ in range(count)]
    for ok in taken:
        if ok:
            slots.release()
    return all(taken)


def test_a_scan_slot_is_given_back_after_a_decode_failure(client, auth):
    image = make_image(size=(512, 512))
    assert post(client, auth, content=image[: len(image) // 2]).status_code == 422
    assert _all_free(main._decode_slots, main.MAX_CONCURRENT_DECODES)


def test_a_scan_slot_is_given_back_when_the_matcher_fails(client, auth, monkeypatch):
    from artlens_ai.fingerprint import ImageError

    def failing(*args):
        raise ImageError("bad")

    monkeypatch.setattr(main.search, "search", failing)
    assert post(client, auth).status_code == 422
    assert _all_free(main._decode_slots, main.MAX_CONCURRENT_DECODES)


def test_a_jpeg_is_checked_at_reduced_size_but_a_truncated_one_is_still_refused(client, auth, monkeypatch):
    from PIL import JpegImagePlugin

    loaded = []
    original_load = JpegImagePlugin.JpegImageFile.load

    def recording(self):
        loaded.append(self.size)
        return original_load(self)

    monkeypatch.setattr(JpegImagePlugin.JpegImageFile, "load", recording)
    assert post(client, auth, content=make_image(size=(1600, 1200))).status_code == 200
    assert loaded[0] == (200, 150)  # validated at 1/8 scale, not full size
    image = make_image(size=(1600, 1200))
    assert post(client, auth, content=image[: len(image) // 2]).status_code == 422


def test_a_scan_is_rate_limited_before_it_waits_for_a_slot(client, auth, monkeypatch):
    monkeypatch.setattr(main, "allow", lambda *args, **kwargs: False)
    monkeypatch.setattr(main._decode_slots, "acquire", lambda timeout=None: pytest.fail("waited for a slot"))
    # An over-limit caller is turned away at once and never holds or waits for a slot.
    assert post(client, auth).status_code == 429


def one_bit_png(size: tuple[int, int]) -> bytes:
    """A black-and-white PNG: a few KB on disk however many pixels its header claims."""
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("1", size).save(buffer, "PNG")
    return buffer.getvalue()


def test_the_pixel_cap_is_25_megapixels():
    assert main.MAX_PIXELS == 25_000_000


# Only refusals: they are turned away from the header, so CI never decodes a 25 MP image.
# The exact-equality case (allowed at the cap) is in test_the_pixel_cap_boundary.
@pytest.mark.parametrize("size", [(5001, 5000), (6000, 5000)])
def test_the_real_25_megapixel_cap(client, auth, size):
    response = post(client, auth, content=one_bit_png(size))
    assert response.status_code == 422
    assert response.json()["detail"] == "Image has too many pixels"
