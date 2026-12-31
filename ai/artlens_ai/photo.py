"""What a scanned photo was like, in a few numbers, so a failed scan can be explained (#493).

    with photo.collect() as facts:
        search.search(...)          # inside: `photo.note(points=812)`
    facts  # {"w": 1024, "h": 768, "kb": 143, "sharp": 212, "light": 187, "points": 812, "closest": 9}

    w, h     the photo's width and height in pixels, as received
    kb       its file size
    sharp    how crisp it is at the size the matcher uses: low means blurred, or an artwork with little
             texture; noise raises it, so a grainy dim photo can look crisp
    light    how far its light spans, darkest 1% to brightest 1%, of 255: low means dim, flat or washed
             out, or an artwork that is dark or pale itself
    points   the details found in the photo as it came
    closest  the most details that agreed with one artwork in any try. The retries (evened light, small
             references, stretched photo) find their own details, so it can be more than `points`. It
             is noted before the look-alike check. 0 means nothing agreed: a poor photo, the right
             artwork missing from the shortlist, or an artwork ArtLens doesn't have

A very sure answer from ArtLens-1 comes before any details are looked for, so it has no `points` or
`closest`. Only numbers are kept, never the photo. Outside `collect()` nothing is measured.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import cv2
import numpy as np

_current: ContextVar[dict[str, int] | None] = ContextVar("artlens_photo_facts", default=None)


@contextmanager
def collect() -> Iterator[dict[str, int]]:
    """Collect the facts noted by everything run inside into the dict yielded."""
    facts: dict[str, int] = {}
    token = _current.set(facts)
    try:
        yield facts
    finally:
        _current.reset(token)


def collecting() -> bool:
    return _current.get() is not None


def note(**facts: float) -> None:
    """Keep each number, rounded, in the current collection, if there is one."""
    current = _current.get()
    if current is not None:
        current.update({name: round(value) for name, value in facts.items()})


def note_closest(agreeing: int) -> None:
    """Keep the highest number of agreeing details seen in this scan, in any try."""
    current = _current.get()
    if current is not None:
        current["closest"] = max(current.get("closest", 0), agreeing)


def sharpness(image: np.ndarray) -> float:
    """The variance of the photo's edges (Laplacian): higher is crisper."""
    return float(cv2.Laplacian(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


def as_field(facts: dict[str, int]) -> str:
    """`w:1024,h:768,sharp:212` for one log field, in the order they were noted."""
    return ",".join(f"{name}:{value}" for name, value in facts.items())
