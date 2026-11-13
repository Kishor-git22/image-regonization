"""What a visitor sees about an uploaded artwork: its colour palette and its skeleton.

These are for display, worked out with our own code from the pixels alone:

- palette: the main colours as hex values with the share of the picture each covers,
  found by k-means over the pixels (OpenCV's k-means, seeded so the answer is repeatable);
- skeleton: the artwork's lines and shapes as a drawing, dark lines on white. Edges are
  found (Canny) on lightness and on the two colour channels of Lab, so shapes that differ
  only in colour are drawn too.

The matcher's own signals live in fingerprint.py; these do not affect matching.
"""

import cv2
import numpy as np

from artlens_ai.fingerprint import normalise

PALETTE_COLOURS = 5
PALETTE_WORK_SIDE = 160
# Colours covering less than this share are noise (a stray highlight), not part of the palette.
MIN_SHARE = 0.02

SKELETON_SIDE = 1024
# Canny thresholds (low, high) for lightness and for the colour channels, on 0 to 255 Lab values.
LIGHTNESS_EDGES = (30, 90)
COLOUR_EDGES = (12, 36)


def palette_colours(image: np.ndarray, colours: int = PALETTE_COLOURS) -> list[dict]:
    """The main colours, biggest share first: [{"hex": "#aabbcc", "share": 0.42}, ...]."""
    rgb = cv2.cvtColor(normalise(image, PALETTE_WORK_SIDE), cv2.COLOR_BGR2RGB).reshape(-1, 3).astype(np.float32)
    wanted = min(colours, len(np.unique(rgb, axis=0)))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    cv2.setRNGSeed(0)
    _, labels, centres = cv2.kmeans(rgb, wanted, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    shares = np.bincount(labels.ravel(), minlength=wanted) / len(labels)
    result = []
    for index in np.argsort(-shares):
        if shares[index] < MIN_SHARE:
            continue
        red, green, blue = np.rint(np.clip(centres[index], 0, 255)).astype(int).tolist()
        result.append({"hex": f"#{red:02x}{green:02x}{blue:02x}", "share": round(float(shares[index]), 3)})
    return result


def skeleton_png(image: np.ndarray) -> bytes:
    """The artwork's lines as a PNG: dark lines on white, at most SKELETON_SIDE pixels."""
    work = normalise(image, SKELETON_SIDE)
    lab = cv2.GaussianBlur(cv2.cvtColor(work, cv2.COLOR_BGR2LAB), (5, 5), 0)
    edges = cv2.Canny(lab[:, :, 0], *LIGHTNESS_EDGES)
    for channel in (1, 2):
        edges |= cv2.Canny(lab[:, :, channel], *COLOUR_EDGES)
    # Thicken the one-pixel edges slightly so the drawing reads on a phone screen.
    edges = cv2.dilate(edges, np.ones((2, 2), np.uint8))
    drawing = 255 - edges
    ok, encoded = cv2.imencode(".png", drawing)
    if not ok:
        raise ValueError("could not encode the skeleton")
    return encoded.tobytes()
