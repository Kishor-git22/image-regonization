"""Make an artwork photo look like a phone photo.

Used two ways: synthetic test queries now, and training pairs for ArtLens-Net in Phase 2.
Every view is reproducible from a seed, so an eval run can be repeated exactly.
"""

from collections.abc import Callable

import cv2
import numpy as np

VIEW_TYPES = ("full", "angled", "zoomed", "partial", "screen")


def _warp(image: np.ndarray, corners: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    source = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32)
    matrix = cv2.getPerspectiveTransform(source, corners.astype(np.float32))
    return cv2.warpPerspective(image, matrix, (width, height), borderMode=cv2.BORDER_REPLICATE)


def full(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Straight on, with mild camera softness and a slight rotation."""
    angle = rng.uniform(-3, 3)
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    return cv2.warpAffine(image, matrix, (width, height), borderMode=cv2.BORDER_REPLICATE)


def angled(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Photographed from one side, so the artwork is a trapezoid."""
    height, width = image.shape[:2]
    shift = rng.uniform(0.12, 0.3)
    side = rng.integers(4)
    pull = shift * (width if side % 2 == 0 else height)
    corners = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float64)
    if side == 0:
        corners[[0, 3], 0] += pull
    elif side == 1:
        corners[[0, 1], 1] += pull
    elif side == 2:
        corners[[1, 2], 0] -= pull
    else:
        corners[[2, 3], 1] -= pull
    return _warp(image, corners)


def zoomed(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A detail filling the frame: 15–45% of the artwork."""
    height, width = image.shape[:2]
    scale = rng.uniform(0.15, 0.45)
    crop_height, crop_width = int(height * scale), int(width * scale)
    top = rng.integers(0, max(1, height - crop_height))
    left = rng.integers(0, max(1, width - crop_width))
    crop = image[top : top + crop_height, left : left + crop_width]
    return cv2.resize(crop, (width, height), interpolation=cv2.INTER_CUBIC)


def partial(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Part of the artwork, cut off by the frame edge."""
    height, width = image.shape[:2]
    keep = rng.uniform(0.45, 0.7)
    if rng.random() < 0.5:
        crop = image[:, : int(width * keep)] if rng.random() < 0.5 else image[:, int(width * (1 - keep)) :]
    else:
        crop = image[: int(height * keep), :] if rng.random() < 0.5 else image[int(height * (1 - keep)) :, :]
    return cv2.resize(crop, (width, height), interpolation=cv2.INTER_CUBIC)


def screen(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A photo of a monitor: glare, a colour cast, moire-like softness and JPEG damage."""
    result = angled(image, rng).astype(np.float32)
    height, width = result.shape[:2]
    # A bright diagonal band of reflected light.
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    band = np.exp(-(((xx + yy) / (width + height) - rng.uniform(0.25, 0.75)) ** 2) / 0.01)
    result += (band * rng.uniform(40, 110))[:, :, None]
    # Screens read cool, so blue is lifted and red held back.
    result *= np.array([rng.uniform(1.02, 1.15), 1.0, rng.uniform(0.88, 0.98)], np.float32)
    result = cv2.GaussianBlur(np.clip(result, 0, 255).astype(np.uint8), (3, 3), 0)
    quality = int(rng.integers(35, 70))
    _, encoded = cv2.imencode(".jpg", result, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return cv2.imdecode(encoded, cv2.IMREAD_COLOR)


GENERATORS: dict[str, Callable[[np.ndarray, np.random.Generator], np.ndarray]] = {
    "full": full,
    "angled": angled,
    "zoomed": zoomed,
    "partial": partial,
    "screen": screen,
}


def camera_noise(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Brightness, blur and sensor grain, the things every phone photo has."""
    result = image.astype(np.float32) * rng.uniform(0.8, 1.2)
    result += rng.normal(0, rng.uniform(1, 6), result.shape)
    result = np.clip(result, 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        blur = int(rng.choice([3, 5]))
        result = cv2.GaussianBlur(result, (blur, blur), 0)
    return result


def make(image: np.ndarray, view_type: str, seed: int) -> np.ndarray:
    """One synthetic view. The same seed and type always give the same image."""
    if view_type not in GENERATORS:
        raise ValueError(f"unknown view type: {view_type}")
    rng = np.random.default_rng(seed)
    return camera_noise(GENERATORS[view_type](image, rng), rng)
