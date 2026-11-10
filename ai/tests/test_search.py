"""The decision logic, driven by fake index results so no services are needed."""

import numpy as np
import pytest
from artlens_ai import search
from artlens_ai.fingerprint import fingerprint
from artlens_ai.search import Candidate, _decide
from artlens_ai.search import search as run_search
from helpers_ai import artwork, jpeg


class FakeQdrant:
    """Returns a fixed shortlist, and records whether it was consulted at all."""

    def __init__(self, hits: list[tuple[str, float, float]]):
        self.hits = hits
        self.queried = False


class FakeValkey:
    def __init__(self, exact: list[str] | None = None):
        self.exact = exact or []


@pytest.fixture
def wiring(monkeypatch, tmp_path):
    """Replace the index layer, so these tests exercise only the decision path."""
    stored: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    def fake_search_vectors(client, print_, limit):
        client.queried = True
        return client.hits[:limit]

    monkeypatch.setattr(search.index, "search_vectors", fake_search_vectors)
    monkeypatch.setattr(search.index, "phash_lookup", lambda cache, phash, **kw: cache.exact)
    monkeypatch.setattr(search.index, "load_keypoints", lambda settings, artwork_id: stored.get(artwork_id))
    return stored


def register(stored, artwork_id: str, image: np.ndarray) -> None:
    print_ = fingerprint(image)
    stored[artwork_id] = (print_.keypoints, print_.descriptors)


def test_the_same_artwork_is_a_match(wiring):
    image = artwork(1, (600, 500))
    register(wiring, "met:1", image)
    client = FakeQdrant([("met:1", 0.99, 0.9)])
    result = run_search(jpeg(image), None, client, FakeValkey())
    assert result.status == "match"
    assert result.artwork_id == "met:1"
    assert result.confidence > 0.5
    assert result.region is not None


def test_an_unknown_artwork_is_refused(wiring):
    register(wiring, "met:1", artwork(1, (600, 500)))
    client = FakeQdrant([("met:1", 0.4, 0.3)])
    result = run_search(jpeg(artwork(2, (600, 500))), None, client, FakeValkey())
    assert result.status == "no_match"
    assert result.artwork_id is None
    assert result.confidence == 0.0


def test_an_empty_shortlist_is_refused(wiring):
    result = run_search(jpeg(artwork()), None, FakeQdrant([]), FakeValkey())
    assert result.status == "no_match"


def test_an_exact_copy_takes_the_phash_route_without_a_vector_search(wiring):
    image = artwork(3, (600, 500))
    register(wiring, "met:3", image)
    client = FakeQdrant([])
    result = run_search(jpeg(image), None, client, FakeValkey(exact=["met:3"]))
    assert result.status == "match"
    assert result.route == "phash"
    assert client.queried is False


def test_a_phash_hit_on_the_wrong_artwork_falls_through_to_the_vector_search(wiring):
    image = artwork(4, (600, 500))
    register(wiring, "met:4", image)
    register(wiring, "met:other", artwork(5, (600, 500)))
    client = FakeQdrant([("met:4", 0.99, 0.9)])
    result = run_search(jpeg(image), None, client, FakeValkey(exact=["met:other"]))
    assert result.status == "match"
    assert result.artwork_id == "met:4"
    assert result.route == "vector"
    assert client.queried is True


def test_a_candidate_with_no_stored_keypoints_is_skipped(wiring):
    image = artwork(6, (600, 500))
    register(wiring, "met:6", image)
    client = FakeQdrant([("met:missing", 0.99, 0.9), ("met:6", 0.98, 0.9)])
    result = run_search(jpeg(image), None, client, FakeValkey())
    assert result.artwork_id == "met:6"


def test_unreadable_bytes_are_reported_as_an_image_problem(wiring):
    from artlens_ai.fingerprint import ImageError

    with pytest.raises(ImageError):
        run_search(b"not an image", None, FakeQdrant([]), FakeValkey())


# The decision table, independent of any image.


def candidate(artwork_id: str, inliers: int) -> Candidate:
    return Candidate(artwork_id=artwork_id, inliers=inliers, score=0.9, region=[[0, 0]] * 4)


def test_enough_inliers_is_a_match():
    result = _decide([candidate("a", search.MATCH_INLIERS)], "vector")
    assert (result.status, result.artwork_id) == ("match", "a")


def test_a_middling_count_offers_candidates():
    checked = [candidate("a", search.MATCH_INLIERS - 1), candidate("b", search.CANDIDATE_INLIERS)]
    result = _decide(checked, "vector")
    assert result.status == "candidates"
    assert [c.artwork_id for c in result.candidates] == ["a", "b"]


def test_too_few_inliers_is_refused():
    assert _decide([candidate("a", search.CANDIDATE_INLIERS - 1)], "vector").status == "no_match"


def test_nothing_checked_is_refused():
    assert _decide([], "vector").status == "no_match"


def test_at_most_three_candidates_are_offered():
    checked = [candidate(str(number), search.CANDIDATE_INLIERS + number) for number in range(6)]
    assert len(_decide(checked, "vector").candidates) == search.MAX_CANDIDATES


def test_confidence_rises_with_inliers_and_is_capped():
    low = _decide([candidate("a", search.MATCH_INLIERS)], "vector").confidence
    high = _decide([candidate("a", search.MATCH_INLIERS * 10)], "vector").confidence
    assert 0 < low < high == 1.0
