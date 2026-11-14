import numpy as np
import pytest
from artlens_ai import views, vocabulary
from artlens_ai.fingerprint import fingerprint
from artlens_ai.vocabulary import (
    Vocabulary,
    assign,
    inverse_document_frequency,
    load,
    rootsift,
    save,
    train,
    weigh,
    weights,
)
from helpers_ai import artwork

rng = np.random.default_rng(1)


def clusters(per: int = 60, spread: float = 0.01) -> tuple[np.ndarray, np.ndarray]:
    """Four tight, well separated groups of 128-d points, and their true centres."""
    centres = np.eye(4, 128, dtype=np.float32)
    points = np.concatenate([centre + rng.normal(0, spread, (per, 128)).astype(np.float32) for centre in centres])
    return points, centres


def test_rootsift_rows_have_unit_length_and_no_negatives():
    features = rootsift(rng.random((10, 128)).astype(np.float32) * 255)
    assert (features >= 0).all()
    assert np.allclose(np.linalg.norm(features, axis=1), 1.0, atol=1e-4)


def test_rootsift_handles_an_all_zero_descriptor():
    assert np.isfinite(rootsift(np.zeros((1, 128), np.float32))).all()


def test_assign_picks_the_nearest_centre():
    points, centres = clusters()
    assert (assign(points, centres) == np.repeat(np.arange(4), 60)).all()


def test_training_recovers_well_separated_clusters():
    points, centres = clusters()
    learned = train(points, words=4, iterations=10)
    # Each true centre has a learned centre right beside it.
    nearest = np.min(np.linalg.norm(centres[:, None] - learned[None], axis=2), axis=1)
    assert (nearest < 0.05).all()


def test_training_is_repeatable_for_a_seed():
    points, _ = clusters()
    assert np.array_equal(train(points, words=4, seed=3), train(points, words=4, seed=3))


def test_training_asks_for_no_more_words_than_samples():
    points, _ = clusters(per=2)
    assert len(train(points, words=4096)) == len(points)


def test_training_on_nothing_is_refused():
    with pytest.raises(ValueError, match="no descriptors"):
        train(np.zeros((0, 128), np.float32))


def test_a_word_in_every_artwork_counts_for_nothing_and_a_rare_word_for_more():
    idf = inverse_document_frequency([np.array([0, 1]), np.array([0]), np.array([0, 2])], words=4)
    assert idf[0] == pytest.approx(0.0)
    assert idf[1] == idf[2] > 0
    assert idf[3] == pytest.approx(np.log(3))  # never seen, treated as maximally rare


def test_weights_have_unit_length_and_drop_zero_idf_words():
    indices, values = weigh(np.array([0, 1, 2]), np.array([5, 2, 1]), np.array([0.0, 1.0, 2.0], np.float32))
    assert 0 not in indices
    assert np.isclose(np.linalg.norm(values), 1.0)


def test_weights_of_nothing_are_empty():
    indices, values = weigh(np.array([0]), np.array([3]), np.array([0.0], np.float32))
    assert len(indices) == len(values) == 0


def _vocabulary_from(images: list[np.ndarray], words: int = 1024) -> Vocabulary:
    descriptor_sets = [fingerprint(image).descriptors for image in images]
    centres = train(rootsift(np.concatenate(descriptor_sets)), words=words)
    counted = [vocabulary.word_counts(descriptors, centres) for descriptors in descriptor_sets]
    return Vocabulary(centres=centres, idf=inverse_document_frequency([d for d, _ in counted], len(centres)))


def _cosine(left, right) -> float:
    shared = dict(zip(*right, strict=True))
    return float(sum(value * shared.get(index, 0.0) for index, value in zip(*left, strict=True)))


# 1 024 words, not fewer: with 64 words the vocabulary is too coarse to tell these six
# fixtures apart (2 of 6 found), the same effect that makes more words better on real art.
@pytest.mark.parametrize("view_type", ["full", "angled"])
def test_a_view_of_an_artwork_shares_more_words_with_it_than_with_others(view_type):
    images = [artwork(seed, (500, 400)) for seed in range(6)]
    model = _vocabulary_from(images)
    stored = [weights(fingerprint(image).descriptors, model) for image in images]
    for number, image in enumerate(images):
        query = weights(fingerprint(views.make(image, view_type, number)).descriptors, model)
        scores = [_cosine(query, document) for document in stored]
        assert int(np.argmax(scores)) == number


def test_save_and_load_round_trip(tmp_path):
    points, _ = clusters()
    model = Vocabulary(centres=train(points, words=4), idf=np.ones(4, np.float32))
    destination = vocabulary.path(tmp_path)
    save(model, destination)
    loaded = load(destination)
    assert np.array_equal(loaded.centres, model.centres)
    assert np.array_equal(loaded.idf, model.idf)
    assert list(destination.parent.iterdir()) == [destination]  # no partial file left behind


def test_a_missing_vocabulary_loads_as_none(tmp_path):
    assert load(vocabulary.path(tmp_path)) is None


def test_a_new_vocabulary_file_is_picked_up_without_a_restart(tmp_path):
    destination = vocabulary.path(tmp_path)
    save(Vocabulary(centres=np.eye(4, 128, dtype=np.float32), idf=np.ones(4, np.float32)), destination)
    assert load(destination).size == 4
    save(Vocabulary(centres=np.eye(8, 128, dtype=np.float32), idf=np.ones(8, np.float32)), destination)
    assert load(destination).size == 8


def test_a_file_holding_pickled_objects_is_refused(tmp_path):
    # allow_pickle=False means a tampered file cannot run code when it is loaded.
    destination = vocabulary.path(tmp_path)
    destination.parent.mkdir(parents=True)
    np.savez(destination, centres=np.array([object()], dtype=object), idf=np.ones(1))
    with pytest.raises(ValueError):
        load(destination)


def test_a_malformed_vocabulary_is_refused(tmp_path):
    destination = vocabulary.path(tmp_path)
    destination.parent.mkdir(parents=True)
    np.savez(destination, centres=np.ones((4, 64), np.float32), idf=np.ones(4, np.float32))
    with pytest.raises(ValueError, match="malformed"):
        load(destination)


def test_weights_do_not_depend_on_where_the_counts_sit_in_memory():
    """Regression: BLAS could round the vector's length differently for different alignments."""
    rng = np.random.default_rng(5)
    distinct = np.arange(300)
    counts = rng.integers(1, 9, 300)
    idf = rng.random(300).astype(np.float32) + 0.1
    expected = weigh(distinct, counts, idf)
    for offset in range(1, 8):
        buffer = np.empty(counts.nbytes + offset, np.uint8)
        moved = np.frombuffer(buffer[offset:].data, counts.dtype)
        moved[:] = counts
        indices, values = weigh(distinct, moved, idf)
        assert np.array_equal(indices, expected[0])
        assert np.array_equal(values, expected[1])


@pytest.mark.parametrize("words", [1, 4096, 32_768, 65_536, 10**9])
def test_distance_blocks_stay_within_the_memory_limit(words):
    rows = vocabulary._block_rows(words)
    assert rows >= 1
    assert rows == 1 or rows * words <= vocabulary._BLOCK_CELLS


def test_assignments_do_not_depend_on_the_block_size(monkeypatch):
    points, centres = clusters()
    expected = assign(points, centres)
    # 4 centres and 10 cells: blocks of 2 features, so the 240 points take 120 blocks.
    monkeypatch.setattr(vocabulary, "_BLOCK_CELLS", 10)
    assert (assign(points, centres) == expected).all()


def test_the_training_sample_grows_with_the_vocabulary():
    assert vocabulary.TRAINING_SAMPLE == vocabulary.WORDS * vocabulary.SAMPLES_PER_WORD
    assert vocabulary.WORDS == 32_768
