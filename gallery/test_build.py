import json
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
import build
from build import Artwork, entry, fetch_artworks, make_thumbnail, render


def _image(path: Path, size=(1200, 800)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, "red").save(path, "JPEG")
    return path


def _embedded(html: str) -> list[dict]:
    start = html.index('type="application/json">') + len('type="application/json">')
    return json.loads(html[start : html.index("</script>", start)])


def test_thumbnail_is_small_and_kept_on_rerun(tmp_path):
    source = _image(tmp_path / "big.jpg")
    target = tmp_path / "thumbs" / "t.jpg"
    assert make_thumbnail(source, target)
    with Image.open(target) as thumb:
        assert max(thumb.size) == build.THUMB_SIZE
    stamp = target.stat().st_mtime_ns
    assert make_thumbnail(source, target)
    assert target.stat().st_mtime_ns == stamp


def test_missing_or_broken_source_gives_no_thumbnail(tmp_path):
    assert not make_thumbnail(tmp_path / "nope.jpg", tmp_path / "t.jpg")
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image")
    assert not make_thumbnail(broken, tmp_path / "t2.jpg")
    assert not (tmp_path / "t2.jpg").exists()


def test_only_jpeg_and_png_are_opened(tmp_path):
    for allowed in ("JPEG", "PNG"):
        source = tmp_path / f"allowed.{allowed}"
        Image.new("RGB", (400, 300), "red").save(source, allowed)
        assert make_thumbnail(source, tmp_path / f"{allowed}.jpg")
    for refused in ("TIFF", "GIF", "BMP", "WEBP"):
        # Named like a stored picture: the content decides, not the file name.
        source = tmp_path / f"{refused}-source.jpg"
        Image.new("RGB", (400, 300), "red").save(source, refused)
        target = tmp_path / f"{refused}.jpg"
        assert not make_thumbnail(source, target)
        assert not target.exists()


def test_entry_points_at_image_and_thumbnail(tmp_path):
    _image(tmp_path / "images/aic/1.jpg")
    item = entry(Artwork("aic:1", "aic", "Lilies", "Monet", "1900", "images/aic/1.jpg"), tmp_path)
    assert item["image"] == "images/aic/1.jpg"
    assert item["thumb"] == "gallery/thumbs/aic/1.jpg"
    assert (tmp_path / item["thumb"]).is_file()


def test_entry_without_image_is_marked_missing(tmp_path):
    for path in (None, "images/met/9.jpg"):
        item = entry(Artwork("met:9", "met", "Gone", "", "", path), tmp_path)
        assert item["image"] is None and item["thumb"] is None


def test_render_escapes_titles_that_try_to_close_the_script():
    hostile = {"id": "met:1", "title": "</script><script>alert(1)</script>", "artist": "<b>x</b>"}
    html = render([hostile])
    assert "<script>alert(1)" not in html
    assert _embedded(html) == [hostile]


def test_fetch_artworks_maps_rows():
    class FakeConnection:
        def execute(self, sql):
            assert "LEFT JOIN artists" in sql
            return self

        def fetchall(self):
            return [("aic:1", "aic", "Lilies", "Monet", "1900", "images/aic/1.jpg")]

    assert fetch_artworks(FakeConnection()) == [Artwork("aic:1", "aic", "Lilies", "Monet", "1900", "images/aic/1.jpg")]
