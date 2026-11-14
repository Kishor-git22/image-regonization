"""Visual words: turn an image's SIFT keypoints into a sparse vector for retrieval.

A vocabulary is a set of cluster centres learned from our own artworks' SIFT descriptors.
Each descriptor is replaced by its nearest centre (its "word"), and an image becomes the
tf-idf weighted count of its words. A zoomed or cropped photo still contains many of the
same small local patches as the full artwork, so it shares many words with it. A single
summary vector of the whole image loses exactly that.

Nothing here is pretrained: the centres come from k-means over the indexed artworks.
"""

import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

# 420 test photos, 10,088 artworks: 4,096 words gave 82.4% overall and 33% on close-ups;
# 16,384 gave 85.2% and 43%; 32,768 gave 86.9% and 45%, with no wrong matches at any size.
WORDS = 32_768
SAMPLES_PER_WORD = 30
TRAINING_SAMPLE = WORDS * SAMPLES_PER_WORD
ITERATIONS = 12
SEED = 0
# Distances are worked out in blocks of at most this many numbers (640 MB as float32), so
# memory stays bounded however many words there are.
_BLOCK_CELLS = 160_000_000


def _block_rows(words: int) -> int:
    """How many features to compare against `words` centres at once."""
    return max(1, _BLOCK_CELLS // max(words, 1))


@dataclass(frozen=True)
class Vocabulary:
    centres: np.ndarray  # (words, 128) float32, in RootSIFT space
    idf: np.ndarray  # (words,) float32
    norms: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "norms", (self.centres**2).sum(axis=1))

    @property
    def size(self) -> int:
        return len(self.centres)


def rootsift(descriptors: np.ndarray) -> np.ndarray:
    """L1-normalise, then square-root. Euclidean distance on the result compares SIFT
    descriptors by the Hellinger kernel, which matches local patches more reliably."""
    values = descriptors.astype(np.float32)
    values /= values.sum(axis=1, keepdims=True) + 1e-7
    return np.sqrt(values)


def assign(features: np.ndarray, centres: np.ndarray, norms: np.ndarray | None = None) -> np.ndarray:
    """The nearest centre for each RootSIFT feature."""
    if norms is None:
        norms = (centres**2).sum(axis=1)
    words = np.empty(len(features), np.int32)
    rows = _block_rows(len(centres))
    for start in range(0, len(features), rows):
        block = features[start : start + rows]
        # |f - c|^2 = |f|^2 - 2 f.c + |c|^2, and |f|^2 is the same for every centre.
        words[start : start + rows] = np.argmin(norms - 2 * block @ centres.T, axis=1)
    return words


def train(samples: np.ndarray, words: int = WORDS, iterations: int = ITERATIONS, seed: int = SEED) -> np.ndarray:
    """k-means over RootSIFT samples. Returns the centres. Deterministic for a given seed."""
    if len(samples) == 0:
        raise ValueError("no descriptors to train a vocabulary on")
    rng = np.random.default_rng(seed)
    k = min(words, len(samples))
    centres = samples[rng.choice(len(samples), k, replace=False)].copy()
    for _ in range(iterations):
        labels = assign(samples, centres)
        sums = np.zeros_like(centres)
        np.add.at(sums, labels, samples)
        counts = np.bincount(labels, minlength=k)
        empty = counts == 0
        centres = sums / np.maximum(counts, 1)[:, None]
        # An empty cluster would be a dead word; restart it on a random sample instead.
        if empty.any():
            centres[empty] = samples[rng.choice(len(samples), int(empty.sum()))]
    return centres.astype(np.float32)


def word_counts(descriptors: np.ndarray, centres: np.ndarray, norms: np.ndarray | None = None):
    """The distinct words in an image and how often each occurs."""
    if len(descriptors) == 0:
        return np.zeros(0, np.int32), np.zeros(0, np.int32)
    return np.unique(assign(rootsift(descriptors), centres, norms), return_counts=True)


def inverse_document_frequency(document_words: list[np.ndarray], words: int) -> np.ndarray:
    """log(N / number of artworks containing the word). Common words count for less."""
    frequency = np.zeros(words, np.float32)
    for distinct in document_words:
        frequency[distinct] += 1
    return np.log(max(len(document_words), 1) / np.maximum(frequency, 1)).astype(np.float32)


def weigh(distinct: np.ndarray, counts: np.ndarray, idf: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Unit-length tf-idf weights, as (word indices, values). The dot product of two such
    vectors is their cosine similarity."""
    values = counts.astype(np.float32) * idf[distinct]
    keep = values > 0
    distinct, values = distinct[keep], values[keep]
    # math.fsum is exact, so the weights are bit-for-bit the same on every CPU. np.linalg.norm
    # can round differently depending on where the array sits in memory (seen on x86 CI).
    norm = math.sqrt(math.fsum((values.astype(np.float64) ** 2).tolist()))
    if norm == 0:
        return np.zeros(0, np.int32), np.zeros(0, np.float32)
    return distinct.astype(np.int32), (values.astype(np.float64) / norm).astype(np.float32)


def weights(descriptors: np.ndarray, vocabulary: Vocabulary) -> tuple[np.ndarray, np.ndarray]:
    """Sparse tf-idf vector for an image's SIFT descriptors."""
    distinct, counts = word_counts(descriptors, vocabulary.centres, vocabulary.norms)
    return weigh(distinct, counts, vocabulary.idf)


def path(data_dir: Path) -> Path:
    return data_dir / "vocabulary" / "words.npz"


def save(vocabulary: Vocabulary, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part.npz")
    np.savez(partial, centres=vocabulary.centres, idf=vocabulary.idf)
    # Replaced only when complete, so a running API never reads a half-written file.
    partial.replace(destination)


def load(source: Path) -> Vocabulary | None:
    """The saved vocabulary, or None if there is none yet. Reloaded when the file changes."""
    if not source.is_file():
        return None
    return _load(source, source.stat().st_mtime_ns)


@lru_cache(maxsize=4)
def _load(source: Path, _modified: int) -> Vocabulary:
    # allow_pickle=False: a tampered file cannot run code when it is read.
    with np.load(source, allow_pickle=False) as data:
        centres, idf = data["centres"].astype(np.float32), data["idf"].astype(np.float32)
    if centres.ndim != 2 or centres.shape[1] != 128 or idf.shape != (len(centres),):
        raise ValueError(f"malformed vocabulary file: {source}")
    return Vocabulary(centres=centres, idf=idf)
