import cv2
import numpy as np


def artwork(seed: int = 0, size: tuple[int, int] = (400, 300)) -> np.ndarray:
    """A deterministic stand-in for a real artwork.

    Real paintings carry fine texture (brushwork, canvas grain) that SIFT locks onto, and
    each one looks unlike the next. Both matter here: flat blocks of colour give almost no
    keypoints, and near-identical fixtures would make different "artworks" match each other.
    """
    generator = np.random.default_rng(seed)
    height, width = size
    # A distinct colour cast per seed, so two artworks are never near-twins.
    base = generator.integers(60, 200, 3)
    image = np.full((height, width, 3), base, np.uint8)
    for _ in range(10):
        x1, x2 = sorted(generator.integers(0, width, 2))
        y1, y2 = sorted(generator.integers(0, height, 2))
        colour = generator.integers(0, 255, 3).tolist()
        cv2.rectangle(image, (int(x1), int(y1)), (int(x2), int(y2)), colour, -1)
        cv2.circle(image, (int(x1), int(y1)), int(generator.integers(8, 40)), colour[::-1], -1)
        cv2.line(image, (int(x1), int(y2)), (int(x2), int(y1)), (20, 20, 20), 2)
    # Texture at several scales. Per-pixel noise would vanish the moment a view is
    # zoomed or resized, while real brushwork survives, so the noise is drawn coarse
    # and upscaled: that leaves features a detector can still find in a zoomed crop.
    texture = np.zeros((height, width), np.float32)
    for cells, weight in ((8, 30.0), (24, 20.0), (64, 14.0)):
        coarse = generator.random((cells, cells), dtype=np.float32)
        texture += cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC) * weight
    textured = image.astype(np.float32) + texture[:, :, None] - texture.mean()
    return np.clip(textured, 0, 255).astype(np.uint8)


def jpeg(image: np.ndarray) -> bytes:
    return cv2.imencode(".jpg", image)[1].tobytes()


def stamped(image: np.ndarray) -> np.ndarray:
    """The same image with the museum's "Not for publication" caption along its top edge."""
    from artlens_ai.stamp import REFERENCE

    caption = cv2.imread(str(REFERENCE), cv2.IMREAD_COLOR)
    marked = image.copy()
    marked[: caption.shape[0], : caption.shape[1]] = caption
    return marked
