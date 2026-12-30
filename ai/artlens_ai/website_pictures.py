"""Make the small picture copies the website shows for the Art Institute of Chicago (#559).

    uv run python -m artlens_ai.website_pictures --out ../artlens-pictures

The museum's picture server refuses to be shown on other websites, so the Artworks page uses our
own copies of its open-access (CC0) pictures. They live in the public artlens-pictures repository,
which GitHub Pages serves, so this repository and the website's deploys stay small. Each copy is
<out>/aic/<number>.webp, at most 800 px, with no metadata. Safe to run again: copies that already
exist are kept, so after new artworks are added it makes only the missing ones. Copies whose artwork
is no longer in the catalogue (withdrawn, for example) are listed, never deleted: remove them by hand.
"""

import argparse
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageCms, ImageOps

from artlens_ai import export_website
from artlens_ai.db import connect
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)

# Large enough to fill the page's large view and be scanned from a screen; about 40 KB a picture.
LONG_SIDE = 800
QUALITY = 70
WORKERS = 4


def _srgb(image: Image.Image) -> Image.Image:
    """The picture in the colours browsers expect; the copy itself carries no colour profile."""
    profile = image.info.get("icc_profile")
    if profile:
        try:
            return ImageCms.profileToProfile(
                image, ImageCms.ImageCmsProfile(BytesIO(profile)), ImageCms.createProfile("sRGB"), outputMode="RGB"
            )
        except (ImageCms.PyCMSError, OSError) as error:
            logger.warning("unreadable colour profile, colours kept as they are: %s", error)
    return image.convert("RGB")


def make_copy(source: Path, target: Path) -> bool:
    """Write the small copy of one picture. False when the picture is missing or unreadable."""
    try:
        with Image.open(source, formats=("JPEG", "PNG")) as image:
            image.draft("RGB", (LONG_SIDE * 2, LONG_SIDE * 2))
            small = _srgb(ImageOps.exif_transpose(image))
        small.thumbnail((LONG_SIDE, LONG_SIDE), Image.Resampling.LANCZOS)
        small.info.clear()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the target and then renamed, so a stopped run never leaves half a picture.
        part = target.with_suffix(".part")
        small.save(part, "WEBP", quality=QUALITY, method=6)
        part.replace(target)
    except (OSError, Image.DecompressionBombError) as error:
        logger.warning("could not copy %s: %s", source, error)
        return False
    return True


def run(settings: Settings, out: Path) -> dict[str, int]:
    with connect(settings) as connection:
        rows = connection.execute(
            "SELECT id, image_path FROM artworks WHERE source = ANY(%s) AND licence = %s "
            "AND event_id IS NULL AND image_path IS NOT NULL ORDER BY id",
            (sorted(export_website.COPIED), export_website.OPEN_LICENCE),
        ).fetchall()
    paths = [(settings.data_dir / image, out / path) for id_, image in rows if (path := export_website.copy_path(id_))]
    missing = [(source, target) for source, target in paths if not target.exists()]
    with ThreadPoolExecutor(min(WORKERS, os.cpu_count() or 1)) as pool:
        made = sum(pool.map(lambda pair: make_copy(*pair), missing))
    unlisted = sorted({*out.glob("*/*.webp")} - {target for _, target in paths})
    for copy in unlisted:
        logger.warning("%s has no artwork in the catalogue any more; delete it and push the pictures", copy)
    counts = {
        "artworks": len(rows),
        "kept": len(paths) - len(missing),
        "made": made,
        "failed": len(missing) - made,
        "unlisted": len(unlisted),
    }
    logger.info("website pictures: %s", counts)
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="a checkout of the artlens-pictures repository")
    if run(Settings(), parser.parse_args().out)["failed"]:
        raise SystemExit("some pictures could not be copied; see the warnings above")


if __name__ == "__main__":
    main()
