"""Make an artwork photo look like a phone photo.

Used two ways: synthetic test queries now, and training pairs for ArtLens-Net in Phase 2.
The "cluttered" view places the whole artwork in a busy scene, as real photos do. The
"oldcam" view is what any poor camera makes of it, old or cheap, any sensor and any pixel
count: every fault drawn at random from a wide range.
Every view is reproducible from a seed, so an eval run can be repeated exactly.
"""

from collections.abc import Callable

import cv2
import numpy as np

VIEW_TYPES = ("full", "angled", "zoomed", "partial", "screen", "cluttered", "oldcam")

# Any poor camera, old or cheap, of any make: each view draws its faults at random from these
# ranges (see docs/MASTER_PLAN.md, "Hard conditions").
OLDCAM_LONG_SIDE = (320, 1600)  # 0.1 MP sensors up to ordinary ones
OLDCAM_JPEG_QUALITY = (10, 60)
OLDCAM_LIGHT = (0.3, 1.1)  # very dim gallery to slightly over-exposed
OLDCAM_NOISE = (2, 18)  # grain, sigma in 0-255 levels

# Hard gallery conditions (#377), from "a person would still try" to "nearly hopeless". Kept apart
# from VIEW_TYPES, so the standard results stay comparable and ArtLens-1 is not trained on them.
HARD_VIEW_TYPES = ("glare", "dim", "blur", "steep", "cutoff")
# These change every pixel, so they are made at the size the photo is sent in: grain added to a
# large picture would be averaged away when it is shrunk.
HARD_AT_SENT_SIZE = ("glare", "dim", "blur")
GLARE_LAMPS = (1, 3)
GLARE_SIZE = (0.10, 0.22)  # of the photo's long side
GLARE_VEIL = (0.08, 0.30)  # pale reflection over the whole picture
DIM_LIGHT = (0.09, 0.35)
DIM_NOISE = (11, 5)  # grain at the darkest and at the lightest end of DIM_LIGHT
BLUR_LENGTH = (0.010, 0.035)  # of the photo's long side
STEEP_DEGREES = (45, 70)
CUTOFF_KEEP = (0.25, 0.6)  # of each side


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


def _clutter(height: int, width: int, rng: np.random.Generator) -> np.ndarray:
    """A busy, non-art background: panels, key-like blocks, text and lines, as on a desk or a wall."""
    base = rng.uniform(30, 200, 3)
    canvas = np.empty((height, width, 3), np.float32)
    canvas[:] = base
    canvas += np.linspace(-30, 30, width, dtype=np.float32)[None, :, None]
    canvas = np.clip(canvas, 0, 255).astype(np.uint8)
    for _ in range(int(rng.integers(25, 45))):
        x, y = int(rng.integers(0, width)), int(rng.integers(0, height))
        w, h = int(rng.integers(width // 30, width // 6)), int(rng.integers(height // 30, height // 6))
        color = tuple(int(c) for c in rng.integers(0, 256, 3))
        cv2.rectangle(canvas, (x, y), (x + w, y + h), color, -1 if rng.random() < 0.6 else 2)
    for _ in range(int(rng.integers(8, 16))):
        x, y = int(rng.integers(0, width)), int(rng.integers(0, height))
        text = "".join(chr(int(c)) for c in rng.integers(65, 91, int(rng.integers(3, 10))))
        color = tuple(int(c) for c in rng.integers(0, 256, 3))
        cv2.putText(canvas, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, float(rng.uniform(0.4, 1.2)), color, 1)
    for _ in range(int(rng.integers(5, 12))):
        start = (int(rng.integers(0, width)), int(rng.integers(0, height)))
        end = (int(rng.integers(0, width)), int(rng.integers(0, height)))
        cv2.line(canvas, start, end, tuple(int(c) for c in rng.integers(0, 256, 3)), int(rng.integers(1, 4)))
    return canvas


def cluttered(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """The whole artwork filling only 30–50% of the photo, surrounded by an unrelated busy scene."""
    height, width = image.shape[:2]
    side = float(np.sqrt(rng.uniform(0.3, 0.5)))
    art_width, art_height = max(1, int(width * side)), max(1, int(height * side))
    art = cv2.resize(image, (art_width, art_height), interpolation=cv2.INTER_AREA)
    canvas = _clutter(height, width, rng)
    # People aim at what they photograph, so the artwork sits near, not exactly at, the centre.
    left = int(np.clip((width - art_width) / 2 + rng.uniform(-0.1, 0.1) * width, 0, width - art_width))
    top = int(np.clip((height - art_height) / 2 + rng.uniform(-0.1, 0.1) * height, 0, height - art_height))
    canvas[top : top + art_height, left : left + art_width] = art
    return canvas


def _lens(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A cheap lens: barrel distortion, dark corners and colour fringes, each only sometimes."""
    height, width = image.shape[:2]
    result = image
    if rng.random() < 0.5:
        strength = rng.uniform(0.02, 0.12)
        ys, xs = np.indices((height, width), np.float32)
        cx, cy = (width - 1) / 2, (height - 1) / 2
        nx, ny = (xs - cx) / cx, (ys - cy) / cy
        factor = 1 + strength * (nx * nx + ny * ny)
        result = cv2.remap(
            result, cx + nx * factor * cx, cy + ny * factor * cy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
        )
    if rng.random() < 0.6:
        ys, xs = np.indices((height, width), np.float32)
        radius = np.hypot((xs - width / 2) / (width / 2), (ys - height / 2) / (height / 2)) / np.sqrt(2)
        result = (
            (result.astype(np.float32) * (1 - rng.uniform(0.2, 0.6) * radius**2)[..., None])
            .clip(0, 255)
            .astype(np.uint8)
        )
    if rng.random() < 0.4:
        shift = int(rng.integers(1, 3, endpoint=True))
        channels = list(cv2.split(result))
        channels[0] = np.roll(channels[0], shift, axis=1)
        channels[2] = np.roll(channels[2], -shift, axis=1)
        result = cv2.merge(channels)
    return result


def _soften(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Weak or fixed focus, or a shaky hand."""
    if rng.random() < 0.3:
        length = int(rng.integers(3, 9, endpoint=True))
        kernel = np.zeros((length, length), np.float32)
        kernel[length // 2, :] = 1.0 / length
        angle = rng.uniform(0, 180)
        rotation = cv2.getRotationMatrix2D((length / 2 - 0.5, length / 2 - 0.5), angle, 1.0)
        kernel = cv2.warpAffine(kernel, rotation, (length, length))
        return cv2.filter2D(image, -1, kernel / max(kernel.sum(), 1e-6))
    blur = int(rng.choice([1, 3, 5, 7]))
    return image if blur == 1 else cv2.GaussianBlur(image, (blur, blur), 0)


def oldcam(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """The artwork straight on, through any poor camera: old, cheap, any sensor, any pixel count.

    Each fault is drawn at random from a wide range: resolution, lens faults, focus, light,
    contrast, colour cast and fading, grain and JPEG compression. The result is shown at the
    original size again, as the app would upload it.
    """
    height, width = image.shape[:2]
    long_side = int(rng.integers(*OLDCAM_LONG_SIDE, endpoint=True))
    scale = min(1.0, long_side / max(height, width))
    small = cv2.resize(image, (max(1, int(width * scale)), max(1, int(height * scale))), interpolation=cv2.INTER_AREA)
    small = _soften(_lens(small, rng), rng).astype(np.float32)
    # Light and contrast: dim or bright, and often flat (washed out) on cheap sensors.
    contrast = rng.uniform(0.5, 1.0)
    small = (small - 128) * contrast + 128
    small *= rng.uniform(*OLDCAM_LIGHT)
    # Colour: a cast in any direction, and faded colour.
    small *= rng.uniform(0.75, 1.25, 3).astype(np.float32)
    grey = small.mean(axis=2, keepdims=True)
    small = grey + (small - grey) * rng.uniform(0.3, 1.0)
    # Grain: worse the darker the photo, as on a small sensor.
    sigma = rng.uniform(*OLDCAM_NOISE)
    small += rng.normal(0, 1, small.shape).astype(np.float32) * sigma * (1.4 - np.clip(small, 0, 255) / 255)
    small = np.clip(small, 0, 255).astype(np.uint8)
    quality = int(rng.integers(*OLDCAM_JPEG_QUALITY, endpoint=True))
    ok, encoded = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if ok:
        small = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_LINEAR)


def glare(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Lamps mirrored in the glass: soft white spots, and a pale veil over everything."""
    height, width = image.shape[:2]
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    result = image.astype(np.float32)
    for _ in range(int(rng.integers(*GLARE_LAMPS, endpoint=True))):
        centre_x, centre_y = rng.uniform(0.2, 0.8) * width, rng.uniform(0.2, 0.8) * height
        size = rng.uniform(*GLARE_SIZE) * max(height, width)
        distance = ((xs - centre_x) / size) ** 2 + ((ys - centre_y) / (size * rng.uniform(0.6, 1))) ** 2
        lamp = np.clip(1.6 * np.exp(-distance), 0, 1)[..., None]
        result = result * (1 - lamp) + 255 * lamp
    veil = rng.uniform(*GLARE_VEIL)
    return np.clip(result * (1 - veil) + 225 * veil, 0, 255).astype(np.uint8)


def dim(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A dark room under warm lamps, with the grain a phone adds in low light."""
    light = rng.uniform(*DIM_LIGHT)
    result = image.astype(np.float32) * light * np.array([0.8, 0.95, 1.1], np.float32)
    result += rng.normal(0, 1, result.shape) * np.interp(light, DIM_LIGHT, DIM_NOISE)
    return np.clip(result, 0, 255).astype(np.uint8)


def blur(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """The phone moved while taking the photo."""
    length = max(3, int(max(image.shape[:2]) * rng.uniform(*BLUR_LENGTH)))
    kernel = np.zeros((length, length), np.float32)
    kernel[length // 2] = 1
    rotation = cv2.getRotationMatrix2D((length / 2 - 0.5, length / 2 - 0.5), rng.uniform(0, 180), 1.0)
    kernel = cv2.warpAffine(kernel, rotation, (length, length))
    return cv2.filter2D(image, -1, kernel / kernel.sum())


def steep(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Seen from far to the left or right, as a camera would see it, on a plain wall."""
    height, width = image.shape[:2]
    turn = np.radians(rng.uniform(*STEEP_DEGREES)) * rng.choice([-1, 1])
    xs = np.array([-width / 2, width / 2, width / 2, -width / 2])
    ys = np.array([-height / 2, -height / 2, height / 2, height / 2])
    depth = 1.6 * max(height, width) + xs * np.sin(turn)
    corners = np.stack([xs * np.cos(turn) / depth, ys / depth], axis=1)
    # Filling the photo as far as it can, in the middle.
    corners -= corners.min(axis=0)
    corners *= min(width / corners[:, 0].max(), height / corners[:, 1].max())
    corners += (np.array([width, height]) - corners.max(axis=0)) / 2
    source = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32)
    matrix = cv2.getPerspectiveTransform(source, corners.astype(np.float32))
    return cv2.warpPerspective(image, matrix, (width, height), borderValue=(205, 210, 212))


def cutoff(image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Only a piece of the artwork in the photo, from anywhere in it."""
    height, width = image.shape[:2]
    keep = rng.uniform(*CUTOFF_KEEP)
    crop_height, crop_width = max(1, int(height * keep)), max(1, int(width * keep))
    top = int(rng.integers(0, height - crop_height, endpoint=True))
    left = int(rng.integers(0, width - crop_width, endpoint=True))
    crop = image[top : top + crop_height, left : left + crop_width]
    return cv2.resize(crop, (width, height), interpolation=cv2.INTER_CUBIC)


GENERATORS: dict[str, Callable[[np.ndarray, np.random.Generator], np.ndarray]] = {
    "full": full,
    "angled": angled,
    "zoomed": zoomed,
    "partial": partial,
    "screen": screen,
    "cluttered": cluttered,
    "oldcam": oldcam,
    "glare": glare,
    "dim": dim,
    "blur": blur,
    "steep": steep,
    "cutoff": cutoff,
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
