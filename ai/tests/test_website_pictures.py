"""The small copies of Chicago's pictures for the website (#559)."""

from io import BytesIO

import pytest
from artlens_ai import website_pictures as wp
from PIL import Image, ImageCms


@pytest.fixture
def pictures(tmp_path):
    folder = tmp_path / "images" / "aic"
    folder.mkdir(parents=True)
    return folder


def save(path, size=(2000, 1000), colour=(200, 30, 30), mode="RGB", **options):
    Image.new(mode, size, colour).save(path, **options)
    return path


def test_a_copy_is_a_small_webp_without_metadata(pictures, tmp_path):
    exif = Image.Exif()
    exif[0x010E] = "private note"
    source = save(pictures / "1.jpg", exif=exif)
    target = tmp_path / "out" / "aic" / "1.webp"
    assert wp.make_copy(source, target)
    with Image.open(target) as copy:
        assert (copy.format, copy.size) == ("WEBP", (800, 400))
        assert not copy.getexif()
        assert "icc_profile" not in copy.info
    assert list(target.parent.iterdir()) == [target]  # no half-written file is left


def test_a_small_picture_is_not_enlarged(pictures, tmp_path):
    target = tmp_path / "1.webp"
    assert wp.make_copy(save(pictures / "1.jpg", size=(300, 500)), target)
    with Image.open(target) as copy:
        assert copy.size == (300, 500)


def test_a_picture_saved_on_its_side_is_turned_upright(pictures, tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # turn a quarter to the right to view
    target = tmp_path / "1.webp"
    assert wp.make_copy(save(pictures / "1.jpg", size=(600, 300), exif=exif), target)
    with Image.open(target) as copy:
        assert copy.size == (300, 600)


def test_grey_pictures_are_copied(pictures, tmp_path):
    target = tmp_path / "1.webp"
    assert wp.make_copy(save(pictures / "1.jpg", mode="L", colour=120), target)
    with Image.open(target) as copy:
        assert copy.convert("RGB").getpixel((5, 5)) == pytest.approx((120, 120, 120), abs=3)


@pytest.mark.parametrize("profile", [ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes(), b"broken"])
def test_colours_survive_with_a_good_or_a_broken_colour_profile(pictures, tmp_path, profile):
    target = tmp_path / "1.webp"
    assert wp.make_copy(save(pictures / "1.jpg", icc_profile=profile, quality=95), target)
    with Image.open(target) as copy:
        assert copy.convert("RGB").getpixel((5, 5)) == pytest.approx((200, 30, 30), abs=6)


def test_colours_are_converted_from_the_pictures_own_profile(pictures, tmp_path):
    # sRGB with its red and blue primaries swapped: a browser would show this red as blue.
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    swapped = srgb.replace(b"rXYZ", b"tmp.").replace(b"bXYZ", b"rXYZ").replace(b"tmp.", b"bXYZ")
    target = tmp_path / "1.webp"
    assert wp.make_copy(save(pictures / "1.jpg", icc_profile=swapped, quality=95), target)
    with Image.open(target) as copy:
        assert copy.convert("RGB").getpixel((5, 5)) == pytest.approx((30, 30, 200), abs=6)


def test_a_missing_or_broken_picture_is_reported_not_raised(pictures, tmp_path):
    broken = pictures / "2.jpg"
    broken.write_bytes(b"not a picture")
    assert not wp.make_copy(pictures / "none.jpg", tmp_path / "1.webp")
    assert not wp.make_copy(broken, tmp_path / "2.webp")
    whole = BytesIO()
    Image.effect_noise((400, 400), 50).save(whole, "JPEG")
    broken.write_bytes(whole.getvalue()[: whole.tell() // 2])  # cut off halfway
    assert not wp.make_copy(broken, tmp_path / "2.webp")
    assert not list(tmp_path.glob("*.webp"))


class Connection:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, query, params):
        assert params == (["aic"], "CC0")
        assert "event_id IS NULL" in query  # never a gallery's upload
        return self

    def fetchall(self):
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_a_run_makes_the_missing_copies_and_keeps_the_others(pictures, tmp_path, monkeypatch, caplog):
    save(pictures / "1.jpg")
    save(pictures / "2.jpg")
    rows = [("aic:1", "images/aic/1.jpg"), ("aic:2", "images/aic/2.jpg"), ("aic:3", "images/aic/3.jpg")]
    monkeypatch.setattr(wp, "connect", lambda _settings: Connection(rows))
    settings = type("Settings", (), {"data_dir": tmp_path})()
    out = tmp_path / "out"
    kept = out / "aic" / "1.webp"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"made before")
    withdrawn = kept.with_name("9.webp")
    withdrawn.write_bytes(b"its artwork was withdrawn")
    assert wp.run(settings, out) == {"artworks": 3, "kept": 1, "made": 1, "failed": 1, "unlisted": 1}
    assert kept.read_bytes() == b"made before"
    assert (out / "aic" / "2.webp").exists()
    assert "9.webp has no artwork" in caplog.text
    assert withdrawn.exists()  # only listed: an empty database must not delete every copy


@pytest.mark.parametrize("failed", [0, 1])
def test_the_command_fails_when_a_picture_could_not_be_copied(monkeypatch, failed):
    monkeypatch.setattr("sys.argv", ["website_pictures", "--out", "somewhere"])
    monkeypatch.setattr(wp, "Settings", lambda: None)
    monkeypatch.setattr(wp, "run", lambda *_: {"failed": failed})
    if failed:
        with pytest.raises(SystemExit, match="could not be copied"):
            wp.main()
    else:
        wp.main()
