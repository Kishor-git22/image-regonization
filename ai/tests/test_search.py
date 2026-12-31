"""The decision logic, driven by fake index results so no services are needed."""

import logging
from types import SimpleNamespace

import numpy as np
import pytest
from artlens_ai import search
from artlens_ai.fingerprint import fingerprint
from artlens_ai.search import Candidate, Result, _decide
from artlens_ai.search import search as run_search
from helpers_ai import artwork, jpeg


class FakeQdrant:
    """Returns fixed shortlists, and records which search was consulted."""

    def __init__(self, hits: list[tuple[str, float, float]], word_hits: list[tuple[str, float]] | None = None):
        self.hits = hits
        self.word_hits = word_hits or []
        self.queried = False
        self.words_queried = False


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

    def fake_search_words(client, indices, values, limit):
        client.words_queried = True
        return client.word_hits[:limit]

    monkeypatch.setattr(search.index, "search_vectors", fake_search_vectors)
    monkeypatch.setattr(search.index, "search_words", fake_search_words)
    monkeypatch.setattr(search.index, "phash_lookup", lambda cache, phash, **kw: cache.exact)
    monkeypatch.setattr(search.index, "load_keypoints", lambda settings, artwork_id: stored.get(artwork_id))
    # No vocabulary by default, so the skeleton fallback is exercised. See `with_words`.
    monkeypatch.setattr(search, "_vocabulary", lambda settings: None)
    # No ArtLens-1 by default, so today's shortlist is exercised. See `with_artlens`.
    monkeypatch.setattr(search, "_embedded", lambda image, settings, client: None)
    return stored


@pytest.fixture
def with_words(monkeypatch, wiring):
    """A vocabulary exists, so the shortlist comes from visual words."""
    monkeypatch.setattr(search, "_vocabulary", lambda settings: object())
    monkeypatch.setattr(search.vocabulary, "weights", lambda descriptors, words: (np.array([1]), np.array([1.0])))
    return wiring


def register(stored, artwork_id: str, image: np.ndarray) -> None:
    print_ = fingerprint(image)
    stored[artwork_id] = search.index.Keypoints(print_.keypoints, print_.descriptors, print_.size)


def test_the_same_artwork_is_a_match(wiring):
    image = artwork(1, (600, 500))
    register(wiring, "met:1", image)
    client = FakeQdrant([("met:1", 0.99, 0.9)])
    result = run_search(jpeg(image), None, client, FakeValkey())
    assert result.status == "match"
    assert result.artwork_id == "met:1"
    assert result.confidence == search.STRONG_CONFIDENCE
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


def test_a_match_needs_30_inliers_and_29_is_only_a_candidate():
    assert search.MATCH_INLIERS == 30
    assert _decide([candidate("a", 30)], "vector").status == "match"
    below = _decide([candidate("a", 29)], "vector")
    assert below.status == "candidates"
    assert below.artwork_id is None


@pytest.mark.parametrize(
    ("inliers", "status", "confidence"),
    [
        (12, "candidates", 0.90),
        (29, "candidates", 0.90),
        (30, "match", 0.95),
        (79, "match", 0.95),
        (80, "match", 0.99),
        (900, "match", 0.99),  # never "certain": the tests cannot show that
        (11, "no_match", 0.0),
    ],
)
def test_confidence_is_the_measured_share_that_was_right(inliers, status, confidence):
    result = _decide([candidate("a", inliers)], "vector")
    assert (result.status, result.confidence) == (status, confidence)


# The visual-words shortlist, used once a vocabulary has been built.


def test_with_a_vocabulary_the_shortlist_comes_from_words_not_skeletons(with_words):
    image = artwork(1, (600, 500))
    register(with_words, "met:1", image)
    client = FakeQdrant(hits=[("met:other", 0.99, 0.9)], word_hits=[("met:1", 0.8)])
    result = run_search(jpeg(image), None, client, FakeValkey())
    assert result.status == "match"
    assert result.artwork_id == "met:1"
    assert result.route == "words"
    assert client.words_queried is True
    assert client.queried is False


def test_no_shared_words_is_refused(with_words):
    result = run_search(jpeg(artwork(2, (600, 500))), None, FakeQdrant(hits=[], word_hits=[]), FakeValkey())
    assert result.status == "no_match"
    assert result.route == "words"


def test_without_a_vocabulary_the_skeleton_fallback_is_used(wiring):
    image = artwork(3, (600, 500))
    register(wiring, "met:3", image)
    client = FakeQdrant(hits=[("met:3", 0.99, 0.9)], word_hits=[("met:other", 0.9)])
    result = run_search(jpeg(image), None, client, FakeValkey())
    assert result.route == "vector"
    assert result.artwork_id == "met:3"
    assert client.words_queried is False


# Coverage: inliers alone are not enough; the match must have a sensible footprint.


def test_many_inliers_with_no_footprint_on_the_artwork_is_not_a_match():
    look_alike = Candidate(artwork_id="a", inliers=search.MATCH_INLIERS * 2, score=0.9, coverage=0.0)
    assert _decide([look_alike], "words").status == "no_match"


def test_a_look_alike_is_not_offered_as_a_candidate_either():
    look_alike = Candidate(artwork_id="a", inliers=search.CANDIDATE_INLIERS + 5, score=0.9, coverage=0.001)
    assert _decide([look_alike], "words").status == "no_match"


def test_a_tight_zoom_covering_a_tenth_of_the_artwork_still_matches():
    zoom = Candidate(artwork_id="a", inliers=search.MATCH_INLIERS, score=0.9, coverage=0.10)
    assert _decide([zoom], "words").artwork_id == "a"


def test_a_look_alike_with_more_inliers_does_not_hide_the_real_match():
    look_alike = Candidate(artwork_id="wrong", inliers=200, score=0.9, coverage=0.0)
    real = Candidate(artwork_id="right", inliers=60, score=0.8, coverage=0.4)
    result = _decide([look_alike, real], "words")
    assert (result.status, result.artwork_id) == ("match", "right")


def test_an_exact_view_still_matches_with_the_coverage_check_on(wiring):
    image = artwork(1, (600, 500))
    register(wiring, "met:1", image)
    result = run_search(jpeg(image), None, FakeQdrant([("met:1", 0.99, 0.9)]), FakeValkey())
    assert result.status == "match"


def test_coverage_is_part_of_every_checked_candidate(wiring):
    image = artwork(2, (600, 500))
    register(wiring, "met:2", image)
    checked = search._verified(None, fingerprint(image), ["met:2"], {})
    assert checked[0].coverage > 0.9


class CallsQdrant(FakeQdrant):
    """Answers each visual-words search in turn: the whole photo first, then each centre crop."""

    def __init__(self, answers: list[list[tuple[str, float]]]):
        super().__init__(hits=[])
        self.answers = answers
        self.calls = 0


@pytest.fixture
def per_call_words(monkeypatch, with_words):
    def fake_search_words(client, indices, values, limit):
        answer = client.answers[client.calls] if client.calls < len(client.answers) else []
        client.calls += 1
        return answer[:limit]

    monkeypatch.setattr(search.index, "search_words", fake_search_words)
    return with_words


DECOYS = [(f"met:decoy{n}", 0.9 - n / 100) for n in range(search.VERIFY_TOP)]


def test_an_artwork_lost_in_a_cluttered_photo_is_found_through_a_centre_crop(per_call_words):
    from artlens_ai import views

    image = artwork(3, (600, 500))
    register(per_call_words, "met:1", image)
    photo = views.cluttered(image, np.random.default_rng(7))
    # The whole photo's shortlist is all background look-alikes; only the crops find the artwork.
    client = CallsQdrant([DECOYS, [("met:1", 0.5)], [("met:1", 0.6)]])
    result = run_search(jpeg(photo), None, client, FakeValkey())
    assert result.status == "match"
    assert result.artwork_id == "met:1"
    assert client.calls == 1 + len(search.CENTRE_CROPS)


def test_a_crop_cannot_force_a_wrong_match_because_geometry_still_decides(per_call_words):
    register(per_call_words, "met:other", artwork(4, (600, 500)))
    client = CallsQdrant([[], [("met:other", 0.9)], [("met:other", 0.9)]])
    result = run_search(jpeg(artwork(5, (600, 500))), None, client, FakeValkey())
    assert result.status == "no_match"


def test_the_shortlist_keeps_the_whole_photo_first_then_adds_each_crop_without_repeats():
    merged = search._merge(["a", "b"], [[("b", 1.0), ("c", 0.9)], [("c", 1.0), ("d", 0.5), ("d", 0.4)]])
    assert merged == ["a", "b", "c", "d"]


def test_centre_crops_give_descriptors_for_a_textured_photo_and_none_for_a_blank_one():
    assert len(search._centre_descriptors(artwork(6, (600, 500)))) == len(search.CENTRE_CROPS)
    assert search._centre_descriptors(np.full((500, 600, 3), 128, np.uint8)) == []


def test_a_region_becomes_fractions_of_the_artwork():
    from artlens_ai.search import as_fractions

    region = [[0.0, 0.0], [256.0, 0.0], [256.0, 100.0], [-51.2, 100.0]]
    assert as_fractions(region, (512, 400)) == [[0.0, 0.0], [0.5, 0.0], [0.5, 0.25], [-0.1, 0.25]]


def test_no_region_or_no_size_gives_no_area():
    from artlens_ai.search import as_fractions

    assert as_fractions(None, (512, 400)) is None
    assert as_fractions([[0.0, 0.0]] * 4, (0, 400)) is None


def test_a_match_carries_its_area():
    area = [[0.1, 0.1], [0.6, 0.1], [0.6, 0.5], [0.1, 0.5]]
    best = Candidate(artwork_id="a", inliers=search.MATCH_INLIERS, score=0.9, region=[[0, 0]] * 4, area=area)
    assert _decide([best], "vector").area == area


# ---------- the even-light retry for poor cameras ----------


def test_even_out_light_turns_a_dim_flat_photo_into_full_contrast():
    import numpy as np
    from artlens_ai.search import even_out_light

    dim = np.tile(np.linspace(30, 90, 400, dtype=np.uint8), (300, 1))
    dim = np.dstack([dim] * 3)
    lifted = even_out_light(dim)
    assert lifted.shape == dim.shape
    assert lifted.min() <= 5 and lifted.max() >= 250


def test_even_out_light_leaves_a_plain_photo_alone():
    import numpy as np
    from artlens_ai.search import even_out_light

    plain = np.full((100, 100, 3), 120, np.uint8)
    assert np.array_equal(even_out_light(plain), plain)


@pytest.fixture
def two_tries(monkeypatch):
    """Answer the first try and the retry with chosen results, and record what was searched."""
    import numpy as np

    tries = []

    def arrange(first: Result, second: Result):
        answers = iter([first, second])
        monkeypatch.setattr(search, "decode", lambda data: np.zeros((10, 10, 3), np.uint8))
        monkeypatch.setattr(search, "even_out_light", lambda image: "lifted")

        def fake(image, *_, **__):
            tries.append(image if isinstance(image, str) else "original")
            return next(answers)

        monkeypatch.setattr(search, "_search", fake)
        monkeypatch.setattr(search, "_exact_match", lambda *a: None)
        monkeypatch.setattr(search, "_embedded", lambda image, settings, client: None)
        # The low-resolution pass has its own tests below; here it never finds anything.
        monkeypatch.setattr(search, "_lowres", lambda *_: None)
        return tries

    return arrange


MATCH = Result(status="match", confidence=0.9, artwork_id="a", route="words")
UNSURE = Result(status="candidates", confidence=0.4, candidates=[Candidate("b", 20, 0.5)], route="words")
NOTHING = Result(status="no_match", confidence=0.0, route="words")


def test_a_sure_match_is_never_retried(two_tries):
    tries = two_tries(MATCH, MATCH)
    assert search.search(b"x", None, None, None) == MATCH
    assert tries == ["original"]


def test_a_failed_photo_is_retried_with_even_light(two_tries):
    tries = two_tries(NOTHING, MATCH)
    result = search.search(b"x", None, None, None)
    assert (result.status, result.artwork_id, result.route) == ("match", "a", "words+light")
    assert tries == ["original", "lifted"]


def test_an_unsure_photo_is_upgraded_only_by_a_sure_retry(two_tries):
    two_tries(UNSURE, NOTHING)
    assert search.search(b"x", None, None, None) == UNSURE


def test_nothing_found_becomes_candidates_if_the_retry_finds_some(two_tries):
    two_tries(NOTHING, UNSURE)
    assert search.search(b"x", None, None, None).route == "words+light"


def test_candidates_are_kept_when_the_retry_only_finds_other_candidates(two_tries):
    two_tries(UNSURE, replace_route(UNSURE, "other"))
    assert search.search(b"x", None, None, None) == UNSURE


def replace_route(result: Result, route: str) -> Result:
    from dataclasses import replace

    return replace(result, route=route)


def test_an_artwork_ranked_last_on_the_shortlist_is_still_checked_and_found(with_words):
    """Regression for #25: only the top 10 used to be verified, so a close-up whose artwork
    ranked lower was never checked."""
    image = artwork(6, (600, 500))
    register(with_words, "met:1", image)
    decoys = [(f"met:decoy{n}", 0.9 - n / 1000) for n in range(search.SHORTLIST - 1)]
    client = FakeQdrant(hits=[], word_hits=[*decoys, ("met:1", 0.1)])
    result = run_search(jpeg(image), None, client, FakeValkey())
    assert (result.status, result.artwork_id) == ("match", "met:1")


def test_the_whole_shortlist_is_verified():
    assert search.VERIFY_TOP >= search.SHORTLIST


# The cheap first pass and the deeper first search.


def test_the_first_pass_skips_a_different_artwork_without_the_full_proof(wiring, monkeypatch):
    register(wiring, "met:other", artwork(21, (600, 500)))
    proofs = []
    monkeypatch.setattr(search, "verify", lambda *args: proofs.append(args) or pytest.fail("full proof ran"))
    assert search._verified(None, fingerprint(artwork(22, (600, 500))), ["met:other"], {}) == []
    assert proofs == []


def test_the_first_pass_lets_the_right_artwork_through_to_the_full_proof(wiring):
    image = artwork(23, (600, 500))
    register(wiring, "met:right", image)
    checked = search._verified(None, fingerprint(image), ["met:right"], {})
    assert [candidate.artwork_id for candidate in checked] == ["met:right"]
    assert checked[0].inliers >= search.MATCH_INLIERS


def test_a_close_up_of_the_artwork_still_passes_the_first_pass(wiring):
    from artlens_ai import views

    image = artwork(24, (900, 1200))
    register(wiring, "met:right", image)
    # A close-up the full proof can match (46 inliers): the first pass must not hide it.
    close_up = views.make(image, "zoomed", 7)
    checked = search._verified(None, fingerprint(close_up, search.QUERY_KEYPOINTS), ["met:right"], {})
    assert [candidate.artwork_id for candidate in checked] == ["met:right"]
    assert checked[0].inliers >= search.MATCH_INLIERS


def test_the_first_search_checks_200_candidates_and_the_even_light_retry_50(monkeypatch):
    depths = []
    monkeypatch.setattr(search, "decode", lambda data: np.zeros((10, 10, 3), np.uint8))
    monkeypatch.setattr(search, "even_out_light", lambda image: image)

    def fake(image, settings, client, cache, verify_top, print_=None, vector=None, **_):
        depths.append(verify_top)
        return NOTHING

    monkeypatch.setattr(search, "_search", fake)
    monkeypatch.setattr(search, "_exact_match", lambda *a: None)
    monkeypatch.setattr(search, "_embedded", lambda image, settings, client: None)
    monkeypatch.setattr(search, "_lowres", lambda *_: None)
    search.search(b"x", None, None, None)
    assert depths == [200, 50] == [search.VERIFY_TOP, search.RETRY_VERIFY_TOP]


def test_only_the_requested_depth_is_asked_for_and_checked(with_words, monkeypatch):
    image = artwork(25, (600, 500))
    register(with_words, "met:1", image)
    decoys = [(f"met:decoy{n}", 0.9 - n / 1000) for n in range(60)]
    asked = []
    original = search.index.search_words

    def recording(client, indices, values, limit):
        asked.append(limit)
        return original(client, indices, values, limit)

    monkeypatch.setattr(search.index, "search_words", recording)
    client = FakeQdrant(hits=[], word_hits=[*decoys, ("met:1", 0.1)])
    shallow = search._search(image, None, client, FakeValkey(), 50)
    assert shallow.status == "no_match"
    assert asked[0] == 50
    deep = search._search(image, None, client, FakeValkey(), 200)
    assert (deep.status, deep.artwork_id) == ("match", "met:1")


# The low-resolution pass, for photos from poor cameras.


@pytest.fixture
def small_references(monkeypatch):
    """Small references kept in memory; the low-resolution word search returns `client.hits`."""
    from artlens_ai.fingerprint import lowres_keypoints

    stored: dict[str, search.index.Keypoints] = {}
    asked = []

    def add(artwork_id: str, image: np.ndarray) -> None:
        points, descriptors, size = lowres_keypoints(image)
        stored[artwork_id] = search.index.Keypoints(points, descriptors, size)

    def fake_search_words(client, indices, values, limit, collection=None):
        asked.append((collection, limit))
        return client.hits[:limit]

    monkeypatch.setattr(search, "_vocabulary", lambda settings: object())
    monkeypatch.setattr(search.vocabulary, "weights", lambda descriptors, words: (np.array([1]), np.array([1.0])))
    monkeypatch.setattr(search.index, "search_words", fake_search_words)
    monkeypatch.setattr(search.index, "load_lowres_keypoints", lambda settings, artwork_id: stored.get(artwork_id))
    add.asked = asked
    return add


class WordHits:
    def __init__(self, hits, collection_ready=True):
        self.hits = hits
        self.collection_ready = collection_ready

    def collection_exists(self, name):
        return self.collection_ready


def dim_and_blurred(image: np.ndarray) -> np.ndarray:
    """A poor camera: shrunk to 320 px, blurred, dark and flat, then enlarged back."""
    import cv2

    height, width = image.shape[:2]
    small = cv2.resize(image, (320, round(320 * height / width)), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (5, 5), 0).astype(np.float32)
    small = np.clip((small - 128) * 0.5 + 128, 0, 255) * 0.4
    return cv2.resize(small.astype(np.uint8), (width, height), interpolation=cv2.INTER_LINEAR)


def test_a_poor_camera_photo_is_matched_against_the_small_reference(small_references):
    image = artwork(31, (900, 1200))
    small_references("met:1", image)
    result = search._lowres(dim_and_blurred(image), None, WordHits([("met:1", 0.9)]))
    assert (result.status, result.artwork_id, result.route) == ("match", "met:1", "lowres")
    assert result.confidence in (search.MATCH_CONFIDENCE, search.STRONG_CONFIDENCE)
    assert result.candidates[0].inliers >= search.MATCH_INLIERS
    assert result.area is not None
    assert small_references.asked == [(search.index.LOWRES_WORDS_COLLECTION, search.LOWRES_VERIFY_TOP)]


def test_the_small_reference_pass_never_matches_a_different_artwork(small_references):
    small_references("met:other", artwork(32, (900, 1200)))
    assert search._lowres(dim_and_blurred(artwork(33, (900, 1200))), None, WordHits([("met:other", 0.9)])) is None


def test_the_small_reference_pass_needs_half_the_artwork_in_view(small_references):
    image = artwork(34, (900, 1200))
    small_references("met:1", image)
    corner = np.ascontiguousarray(image[:450, :600])  # a quarter of the artwork
    assert search._lowres(corner, None, WordHits([("met:1", 0.9)])) is None


def test_the_small_reference_pass_refuses_a_match_on_one_small_mark(small_references, monkeypatch):
    image = artwork(31, (900, 1200))
    small_references("met:1", image)
    monkeypatch.setattr("artlens_ai.verify._spread", lambda *_: search.MIN_SPREAD - 0.001)
    assert search._lowres(dim_and_blurred(image), None, WordHits([("met:1", 0.9)])) is None


def test_the_small_reference_pass_does_nothing_without_a_vocabulary(monkeypatch):
    monkeypatch.setattr(search, "_vocabulary", lambda settings: None)
    assert search._lowres(artwork(35, (600, 500)), None, None) is None


@pytest.fixture
def lowres_calls(monkeypatch):
    """Normal searches give `first` then `second`; record whether the low-resolution pass ran."""
    calls = []

    def arrange(first: Result, second: Result, small: Result | None, gate: int):
        answers = iter([first, second])
        monkeypatch.setattr(search, "decode", lambda data: artwork(36, (600, 500)))
        monkeypatch.setattr(search, "_search", lambda *args, **kwargs: next(answers))
        monkeypatch.setattr(search, "_exact_match", lambda *a: None)
        monkeypatch.setattr(search, "_embedded", lambda image, settings, client: None)
        monkeypatch.setattr(search, "LOWRES_GATE_POINTS", gate)
        monkeypatch.setattr(search, "_lowres", lambda *args: calls.append("lowres") or small)
        return calls

    return arrange


LOWRES_MATCH = Result(status="match", confidence=0.5, artwork_id="small", route="lowres")


def test_a_low_detail_photo_that_misses_gets_the_small_reference_pass(lowres_calls):
    calls = lowres_calls(NOTHING, NOTHING, LOWRES_MATCH, gate=100_000)
    assert search.search(b"x", None, None, None) == LOWRES_MATCH
    assert calls == ["lowres"]


def test_a_detailed_photo_never_gets_the_small_reference_pass(lowres_calls):
    calls = lowres_calls(NOTHING, NOTHING, LOWRES_MATCH, gate=0)
    assert search.search(b"x", None, None, None) == NOTHING
    assert calls == []


def test_the_small_reference_pass_never_runs_after_a_match(lowres_calls):
    calls = lowres_calls(MATCH, NOTHING, LOWRES_MATCH, gate=100_000)
    assert search.search(b"x", None, None, None) == MATCH
    calls = lowres_calls(NOTHING, MATCH, LOWRES_MATCH, gate=100_000)
    assert search.search(b"x", None, None, None).route == "words+light"
    assert calls == []


def test_when_the_small_reference_pass_finds_nothing_the_earlier_answer_stands(lowres_calls):
    lowres_calls(UNSURE, NOTHING, None, gate=100_000)
    assert search.search(b"x", None, None, None) == UNSURE
    lowres_calls(NOTHING, UNSURE, None, gate=100_000)
    assert search.search(b"x", None, None, None).route == "words+light"


def test_before_build_index_has_made_the_small_references_the_scan_answers_as_before(small_references):
    image = artwork(37, (900, 1200))
    small_references("met:1", image)
    client = WordHits([("met:1", 0.9)], collection_ready=False)
    assert search._lowres(dim_and_blurred(image), None, client) is None
    assert small_references.asked == []  # the missing collection is never queried


# The nearest artwork on a no-match.


def test_a_weak_candidate_is_offered_as_the_nearest_on_a_no_match():
    result = _decide([candidate("a", search.NEAREST_MIN_INLIERS)], "vector")
    assert result.status == "no_match"
    assert result.artwork_id is None and result.candidates == []
    assert result.nearest.artwork_id == "a"


def test_too_little_evidence_gives_no_nearest():
    assert _decide([candidate("a", search.NEAREST_MIN_INLIERS - 1)], "vector").nearest is None
    assert _decide([], "vector").nearest is None


def test_a_look_alike_with_no_footprint_is_never_the_nearest():
    look_alike = Candidate(artwork_id="a", inliers=search.NEAREST_MIN_INLIERS + 2, score=0.9, coverage=0.0)
    assert _decide([look_alike], "vector").nearest is None


def test_matches_and_candidates_never_carry_a_nearest():
    assert _decide([candidate("a", search.MATCH_INLIERS)], "vector").nearest is None
    assert _decide([candidate("a", search.CANDIDATE_INLIERS)], "vector").nearest is None


def test_the_stronger_nearest_of_the_two_tries_is_kept(two_tries):
    weak = Result(status="no_match", confidence=0.0, route="words", nearest=Candidate("a", 8, 0.5))
    strong = Result(status="no_match", confidence=0.0, route="words", nearest=Candidate("b", 11, 0.5))
    two_tries(weak, strong)
    result = search.search(b"x", None, None, None)
    assert (result.status, result.nearest.artwork_id) == ("no_match", "b")
    assert result.route == "words, nearest from words+light"
    two_tries(strong, weak)
    assert search.search(b"x", None, None, None).nearest.artwork_id == "b"


def test_stage_times_are_recorded_and_the_result_is_unchanged(with_words):
    image = artwork(1, (600, 500))
    register(with_words, "met:1", image)
    untimed = run_search(jpeg(image), None, FakeQdrant([], word_hits=[("met:1", 0.8)]), FakeValkey())
    with search.timing.collect() as stages:
        timed = run_search(jpeg(image), None, FakeQdrant([], word_hits=[("met:1", 0.8)]), FakeValkey())
    assert timed == untimed
    assert {"decode", "fingerprint", "phash", "words", "load", "prefilter", "verify"} <= set(stages)
    assert "crops" not in stages  # a sure match on the whole photo skips the centre crops
    assert "light" not in stages  # and the light retry
    assert all(ms >= 0 for ms in stages.values())


def test_a_refusal_times_the_light_retry_too(with_words):
    image = artwork(1, (600, 500))
    register(with_words, "met:1", artwork(2, (600, 500)))
    untimed = run_search(jpeg(image), None, FakeQdrant([], word_hits=[("met:1", 0.8)]), FakeValkey())
    with search.timing.collect() as stages:
        result = run_search(jpeg(image), None, FakeQdrant([], word_hits=[("met:1", 0.8)]), FakeValkey())
    assert result == untimed
    assert result.status != "match"
    assert "light" in stages


def test_the_small_reference_pass_gives_the_same_result_when_timed(small_references):
    image = artwork(31, (900, 1200))
    small_references("met:1", image)
    untimed = search._lowres(dim_and_blurred(image), None, WordHits([("met:1", 0.9)]))
    with search.timing.collect():
        timed = search._lowres(dim_and_blurred(image), None, WordHits([("met:1", 0.9)]))
    assert timed == untimed
    assert timed.status == "match"


def test_every_stage_a_scan_records_is_in_the_eval_table(with_words):
    from artlens_ai.eval import STAGES

    register(with_words, "met:1", artwork(2, (600, 500)))
    with search.timing.collect() as stages:
        run_search(jpeg(artwork(1, (600, 500))), None, FakeQdrant([], word_hits=[("met:1", 0.8)]), FakeValkey())
    assert "light" in stages  # a refusal, so the retry runs too
    assert set(stages) <= set(STAGES)


def test_a_scan_notes_what_the_photo_was_like_and_finds_the_same(with_words):
    image = artwork(1, (600, 500))  # height, width
    register(with_words, "met:1", image)
    data, hits = jpeg(image), [("met:1", 0.8)]
    plain = run_search(data, None, FakeQdrant([], word_hits=hits), FakeValkey())
    with search.photo.collect() as facts:
        noted = run_search(data, None, FakeQdrant([], word_hits=hits), FakeValkey())
    assert noted == plain
    assert list(facts) == ["w", "h", "kb", "sharp", "light", "points", "closest"]
    assert (facts["w"], facts["h"], facts["kb"]) == (500, 600, round(len(data) / 1024))
    assert facts["closest"] >= search.MATCH_INLIERS
    assert facts["points"] >= facts["closest"]


def test_a_dim_blurred_photo_is_told_apart_from_a_good_one(with_words, monkeypatch):
    monkeypatch.setattr(search, "_lowres", lambda image, settings, client: None)
    seen = []
    for image in (artwork(1, (600, 500)), dim_and_blurred(artwork(1, (600, 500)))):
        with search.photo.collect() as facts:
            run_search(jpeg(image), None, FakeQdrant([]), FakeValkey())
        seen.append(facts)
    good, poor = seen
    assert poor["light"] < good["light"]
    assert poor["sharp"] < good["sharp"]
    assert poor["points"] < good["points"]


def test_a_photo_no_artwork_comes_near_has_a_closest_of_zero(with_words):
    with search.photo.collect() as facts:
        result = run_search(jpeg(artwork(1, (600, 500))), None, FakeQdrant([]), FakeValkey())
    assert (result.status, facts["closest"]) == ("no_match", 0)


def test_the_photo_is_not_measured_when_nobody_collects(with_words, monkeypatch):
    monkeypatch.setattr(search.photo, "sharpness", lambda image: pytest.fail("measured"))
    run_search(jpeg(artwork(1, (600, 500))), None, FakeQdrant([]), FakeValkey())


# Stopping at a sure match (#219): the rest of the shortlist is not proven wrong one by one.


@pytest.fixture
def geometry(monkeypatch):
    """Each candidate's inliers and coverage are set by the test; records which were checked."""
    proofs: dict[str, tuple[int, float]] = {}
    checked: list[str] = []
    current = {}
    stored = search.index.Keypoints(np.zeros((1, 2)), np.zeros((1, 128), np.float32), (100, 100))

    def load(settings, artwork_id):
        current["id"] = artwork_id
        return stored

    def prove(*_):
        checked.append(current["id"])
        return SimpleNamespace(inliers=proofs[current["id"]][0], region=None, spread=1.0)

    monkeypatch.setattr(search.index, "load_keypoints", load)
    weak: set[str] = set()  # candidates the cheap prefilter drops before the full proof

    def pairs(*_):
        return (range(0 if current["id"] in weak else search.PREFILTER_MATCHES), None)

    monkeypatch.setattr(search, "ratio_test_pairs", pairs)
    monkeypatch.setattr(search, "verify", prove)
    monkeypatch.setattr(search, "coverage", lambda region, size: proofs[current["id"]][1])
    print_ = SimpleNamespace(descriptors=np.zeros((8, 128), np.float32), keypoints=None, size=(100, 100))
    return SimpleNamespace(
        proofs=proofs, checked=checked, weak=weak, run=lambda ids: search._verified(None, print_, ids, {})
    )


def test_a_sure_match_stops_the_rest_of_the_shortlist(geometry):
    geometry.proofs.update({"a": (3, 0.5), "b": (search.SURE_INLIERS, 0.9), "c": (400, 0.9)})
    found = geometry.run(["a", "b", "c"])
    assert geometry.checked == ["a", "b"]
    assert [candidate.artwork_id for candidate in found] == ["b", "a"]


def test_a_match_below_sure_still_checks_every_candidate(geometry):
    geometry.proofs.update(
        {"a": (search.MATCH_INLIERS, 0.9), "b": (search.MATCH_INLIERS + 1, 0.9), "c": (search.SURE_INLIERS - 1, 0.9)}
    )
    found = geometry.run(["a", "b", "c"])
    assert geometry.checked == ["a", "b", "c"]
    assert found[0].artwork_id == "c"


def test_many_inliers_without_coverage_do_not_stop_the_check(geometry):
    geometry.proofs.update({"a": (300, search.MIN_COVERAGE / 2), "b": (80, 0.9)})
    found = geometry.run(["a", "b"])
    assert geometry.checked == ["a", "b"]
    assert search._decide(found, "words").artwork_id == "b"


def test_stopping_early_picks_the_same_artwork_as_a_full_check(geometry, monkeypatch):
    geometry.proofs.update({"a": (5, 0.3), "b": (120, 0.95), "c": (8, 0.4), "d": (2, 0.1)})
    early = search._decide(geometry.run(["a", "b", "c", "d"]), "words")
    monkeypatch.setattr(search, "SURE_INLIERS", 10**6)
    full = search._decide(geometry.run(["a", "b", "c", "d"]), "words")
    assert (early.status, early.artwork_id, early.confidence) == (full.status, full.artwork_id, full.confidence)


def test_the_first_sure_candidate_wins_even_if_a_later_one_has_more_inliers(geometry, monkeypatch):
    # The price of stopping early: a later candidate with more inliers is never checked. In
    # practice that is another record of the same picture (see SURE_INLIERS); the confidence
    # shown is 1.0 either way, but the artwork, region and area come from the first one.
    geometry.proofs.update({"a": (search.SURE_INLIERS, 0.9), "b": (search.SURE_INLIERS * 3, 0.9)})
    early = search._decide(geometry.run(["a", "b"]), "words")
    monkeypatch.setattr(search, "SURE_INLIERS", 10**6)
    full = search._decide(geometry.run(["a", "b"]), "words")
    assert (early.artwork_id, full.artwork_id) == ("a", "b")
    assert (early.status, early.confidence) == (full.status, full.confidence) == ("match", search.STRONG_CONFIDENCE)


def test_a_sure_first_candidate_is_the_only_one_checked(geometry):
    geometry.proofs.update({"a": (search.SURE_INLIERS, 0.9), "b": (500, 0.9)})
    geometry.run(["a", "b"])
    assert geometry.checked == ["a"]


def test_coverage_of_exactly_the_minimum_is_enough_to_stop(geometry):
    geometry.proofs.update({"a": (search.SURE_INLIERS, search.MIN_COVERAGE), "b": (500, 0.9)})
    geometry.run(["a", "b"])
    assert geometry.checked == ["a"]


def test_a_candidate_dropped_by_the_prefilter_does_not_stop_the_check(geometry):
    geometry.proofs.update({"a": (500, 0.9), "b": (3, 0.5), "c": (search.SURE_INLIERS, 0.9), "d": (500, 0.9)})
    geometry.weak.add("a")
    found = geometry.run(["a", "b", "c", "d"])
    assert geometry.checked == ["b", "c"]
    assert [candidate.artwork_id for candidate in found] == ["c", "b"]


def test_the_weakest_possible_stop_still_shows_the_highest_confidence(geometry):
    # A stop at exactly SURE_INLIERS must already read the highest, or stopping would lower the confidence
    # a full check could show; setting SURE_INLIERS below STRONG_INLIERS fails here.
    geometry.proofs.update({"a": (search.SURE_INLIERS, 0.9), "b": (500, 0.9)})
    result = search._decide(geometry.run(["a", "b"]), "words")
    assert geometry.checked == ["a"]
    assert (result.status, result.artwork_id, result.confidence) == ("match", "a", search.STRONG_CONFIDENCE)


# Centre crops only when the whole photo has no sure match (#219 step 3).


@pytest.fixture
def crops(monkeypatch, geometry):
    """The whole photo's and each crop's word hits are set by the test; records crop searches."""
    hits = SimpleNamespace(whole=[], crops=[], crop_searches=0, word_searches=0)

    def search_words(client, indices, values, limit):
        # Within one _search: the first word search is the whole photo's, any later ones the crops'.
        hits.word_searches += 1
        return hits.whole[:limit] if hits.word_searches == 1 else hits.crops.pop(0)

    def centre(image):
        hits.crop_searches += 1
        return [np.zeros((4, 128), np.float32) for _ in hits.crops]

    monkeypatch.setattr(search, "_vocabulary", lambda settings: object())
    monkeypatch.setattr(search.vocabulary, "weights", lambda descriptors, words: (np.array([1]), np.array([1.0])))
    monkeypatch.setattr(search.index, "search_words", search_words)
    monkeypatch.setattr(search.index, "phash_lookup", lambda cache, phash, **kw: [])
    monkeypatch.setattr(search, "_centre_descriptors", centre)
    print_ = SimpleNamespace(phash=0, descriptors=np.zeros((8, 128), np.float32), keypoints=None, size=(100, 100))

    def run():
        hits.word_searches = 0
        return search._search(np.zeros((100, 100, 3), np.uint8), None, None, None, print_=print_)

    hits.run = run
    return hits


def test_a_sure_match_on_the_whole_photo_skips_the_centre_crops(crops, geometry):
    geometry.proofs.update({"a": (3, 0.5), "b": (search.SURE_INLIERS, 0.9), "c1": (500, 0.9)})
    crops.whole = [("a", 0.9), ("b", 0.8)]
    crops.crops = [[("c1", 0.7)]]
    with search.timing.collect() as stages:
        result = crops.run()
    assert crops.crop_searches == 0
    assert "crops" not in stages
    assert geometry.checked == ["a", "b"]
    assert (result.status, result.artwork_id) == ("match", "b")


def test_without_a_sure_match_the_crops_are_searched_and_checked(crops, geometry):
    geometry.proofs.update({"a": (search.MATCH_INLIERS, 0.9), "c1": (3, 0.5), "c2": (200, 0.9)})
    crops.whole = [("a", 0.9)]
    crops.crops = [[("c1", 0.7)], [("c2", 0.6)]]
    with search.timing.collect() as stages:
        result = crops.run()
    assert crops.crop_searches == 1
    assert "crops" in stages  # the eval's stage table depends on this name
    assert geometry.checked == ["a", "c1", "c2"]
    assert (result.status, result.artwork_id) == ("match", "c2")


def test_a_crop_candidate_already_checked_is_not_checked_again(crops, geometry):
    geometry.proofs.update({"a": (search.MATCH_INLIERS, 0.9), "b": (3, 0.5), "c": (4, 0.5)})
    crops.whole = [("a", 0.9), ("b", 0.8)]
    crops.crops = [[("b", 0.7), ("c", 0.6)], [("a", 0.5)]]
    crops.run()
    assert geometry.checked == ["a", "b", "c"]


def test_the_answer_is_the_same_as_checking_the_old_merged_shortlist(crops, geometry):
    geometry.proofs.update(
        {"a": (20, 0.9), "b": (search.MATCH_INLIERS, 0.8), "c": (search.SURE_INLIERS, 0.9), "d": (400, 0.9)}
    )
    crops.whole = [("a", 0.9), ("b", 0.8)]
    crops.crops = [[("c", 0.7)], [("d", 0.6), ("a", 0.5)]]
    lazy = crops.run()
    lazy_checked = list(geometry.checked)
    geometry.checked.clear()
    merged = search._merge(["a", "b"], [[("c", 0.7)], [("d", 0.6), ("a", 0.5)]])
    old = search._decide(geometry.run(merged), "words")
    assert lazy == old
    assert lazy_checked == geometry.checked == ["a", "b", "c"]  # c is sure, so d is never reached
    assert lazy.artwork_id == "c"


def test_a_tie_between_whole_photo_and_crop_candidates_resolves_as_before(crops, geometry):
    geometry.proofs.update({"a": (40, 0.9), "b": (3, 0.5), "c": (40, 0.9)})
    crops.whole = [("a", 0.0), ("b", 0.0)]
    crops.crops = [[("c", 0.0)], []]
    lazy = crops.run()
    geometry.checked.clear()
    old = search._decide(geometry.run(search._merge(["a", "b"], [[("c", 0.0)], []])), "words")
    assert lazy == old
    assert lazy.artwork_id == "a"  # equal inliers and score: the whole photo's candidate stays first


def test_many_inliers_with_too_little_coverage_still_search_the_crops(crops, geometry):
    geometry.proofs.update({"a": (500, search.MIN_COVERAGE / 2), "c": (search.MATCH_INLIERS, 0.9)})
    crops.whole = [("a", 0.9)]
    crops.crops = [[("c", 0.7)]]
    result = crops.run()
    assert crops.crop_searches == 1
    assert (result.status, result.artwork_id) == ("match", "c")


def test_nothing_on_either_list_is_a_no_match(crops, geometry):
    result = crops.run()
    assert (result.status, result.route, crops.crop_searches) == ("no_match", "words", 1)


def test_without_a_vocabulary_no_crops_are_searched(crops, geometry, monkeypatch):
    geometry.proofs.update({"a": (search.MATCH_INLIERS, 0.9)})
    monkeypatch.setattr(search, "_vocabulary", lambda settings: None)
    monkeypatch.setattr(search.index, "search_vectors", lambda client, print_, limit: [("a", 0.9, 0.9)])
    result = crops.run()
    assert crops.crop_searches == 0
    assert (result.status, result.artwork_id, result.route) == ("match", "a", "vector")


# ArtLens-1 shortlist (#238).


NO_STEEP = SimpleNamespace(steep_angle=False)
CROPS_ONLY = SimpleNamespace(crop_embeddings=True, steep_angle=False)


@pytest.fixture
def with_artlens(monkeypatch, with_words):
    """ArtLens-1 is loaded: search_embeddings answers from `client.nearest`, and depths are recorded."""
    asked = []

    def fake_search_words(client, indices, values, limit):
        asked.append(("words", limit))
        return client.word_hits[:limit]

    def fake_search_embeddings(client, vector, limit):
        asked.append(("embedding", limit))
        return client.nearest[:limit]

    monkeypatch.setattr(search.index, "search_words", fake_search_words)
    monkeypatch.setattr(search.index, "search_embeddings", fake_search_embeddings)
    monkeypatch.setattr(search, "_embedded", lambda image, settings, client: np.ones(4, np.float32))
    # Crop vectors not built yet, unless a test says otherwise (#268).
    monkeypatch.setattr(search, "_crops_ready", lambda client: False)
    # The full check, unless a test turns the fast path on (#269).
    monkeypatch.setattr(search, "_fast_on", lambda settings: False)
    return SimpleNamespace(stored=with_words, asked=asked)


def artlens_client(word_hits, nearest):
    client = FakeQdrant([], word_hits)
    client.nearest = nearest
    return client


def test_with_artlens_the_shortlist_is_ten_by_words_and_ten_by_embedding(with_artlens):
    image = artwork(40, (600, 500))
    register(with_artlens.stored, "met:1", image)
    words = [(f"met:decoy{n}", 0.9) for n in range(30)]
    result = run_search(jpeg(image), None, artlens_client(words, [("met:1", 0.8)]), FakeValkey())
    assert (result.status, result.artwork_id, result.route) == ("match", "met:1", "words+artlens")
    assert with_artlens.asked[:2] == [("words", search.EMBEDDING_TOP), ("embedding", search.EMBEDDING_TOP)]


def test_with_artlens_an_artwork_only_the_embedding_finds_is_still_proven_by_geometry(with_artlens):
    register(with_artlens.stored, "met:other", artwork(41, (600, 500)))
    client = artlens_client([], [("met:other", 0.99)])
    assert run_search(jpeg(artwork(42, (600, 500))), NO_STEEP, client, FakeValkey()).status == "no_match"


def test_the_embedding_nearest_come_first_then_the_words_without_repeats_keeping_word_scores():
    merged = search._with_nearest([("a", 3.0), ("b", 2.0)], [("c", 0.9), ("a", 0.8)])
    assert merged == [("c", 0.0), ("a", 3.0), ("b", 2.0)]


def test_with_artlens_the_crops_are_fingerprinted_again_and_searched_ten_deep(with_artlens, monkeypatch):
    image = artwork(43, (600, 500))
    register(with_artlens.stored, "met:1", image)
    cropped = []

    def centre(photo):
        cropped.append(photo.shape)
        return [np.zeros((5, 128), np.float32)]

    monkeypatch.setattr(search, "_centre_descriptors", centre)
    words = [(f"met:decoy{n}", 0.9) for n in range(30)]
    client = artlens_client(words, [])
    client.word_hits = words  # the crops find nothing new either
    run_search(jpeg(image), NO_STEEP, client, FakeValkey())
    assert cropped, "the crops were not fingerprinted again"
    assert ("words", search.CROP_VERIFY) in with_artlens.asked


def test_light_range_is_the_lightness_span_of_the_photo():
    assert search.light_range(np.full((100, 100, 3), 120, np.uint8)) == 0
    stripes = np.zeros((100, 100, 3), np.uint8)
    stripes[:, 50:] = 255
    assert search.light_range(stripes) == pytest.approx(255, abs=1)


@pytest.fixture
def gated(monkeypatch):
    """Two tries as in `two_tries`, with ArtLens-1 on and a chosen light range."""
    tries = []

    def arrange(vector, light: float, answers=(NOTHING, MATCH)):
        answers = iter(answers)
        monkeypatch.setattr(search, "_fast_on", lambda settings: False)
        monkeypatch.setattr(search, "decode", lambda data: np.zeros((10, 10, 3), np.uint8))
        monkeypatch.setattr(search, "even_out_light", lambda image: "lifted")
        monkeypatch.setattr(search, "_embedded", lambda image, settings, client: vector)
        monkeypatch.setattr(search, "light_range", lambda image: light)
        monkeypatch.setattr(search, "_lowres", lambda *_: None)

        def fake(image, settings, client, cache, verify_top=search.VERIFY_TOP, print_=None, vector=None, **_):
            tries.append(
                (image if isinstance(image, str) else "original", verify_top, vector, _.get("phash_checked", False))
            )
            return next(answers)

        monkeypatch.setattr(search, "_search", fake)
        monkeypatch.setattr(search, "_exact_match", lambda *a: None)
        return tries

    return arrange


def test_with_artlens_a_well_lit_miss_gets_a_wider_words_only_check_not_even_light(gated):
    vector = np.ones(4)
    tries = gated(vector, search.LIGHT_GATE)
    result = search.search(b"x", None, None, None)
    assert (result.status, result.route) == ("match", f"{MATCH.route}+wide")
    assert tries[0][:2] == ("original", search.VERIFY_TOP) and tries[0][2] is vector
    # Same photo, same fingerprint: its pHash was already checked, so the wide pass skips it.
    assert tries[1] == ("original", search.RETRY_VERIFY_TOP, None, True)


def test_with_artlens_a_dim_miss_just_below_the_gate_is_retried_with_its_vector(gated):
    vector = np.ones(4)
    tries = gated(vector, search.LIGHT_GATE - 0.1)
    assert search.search(b"x", None, None, None).route == f"{MATCH.route}+light"
    assert tries[1][:2] == ("lifted", search.RETRY_VERIFY_TOP) and tries[1][2] is vector
    assert tries[1][3] is False  # a different image, so its own pHash is checked


def test_without_artlens_every_miss_is_retried_as_before(gated):
    tries = gated(None, 255)
    assert search.search(b"x", None, None, None).status == "match"
    assert [(image, top) for image, top, *_ in tries] == [
        ("original", search.VERIFY_TOP),
        ("lifted", search.RETRY_VERIFY_TOP),
    ]


def test_without_the_model_no_embedding_is_made(monkeypatch):
    monkeypatch.setattr(search.embedding, "available", lambda settings: False)
    client = SimpleNamespace(collection_exists=lambda name: pytest.fail("Qdrant asked"))
    assert search._embedded(np.zeros((10, 10, 3), np.uint8), None, client) is None


class CountingQdrant:
    """Answers how many artworks and ArtLens-1 vectors are stored, and counts the questions."""

    def __init__(self, stored: int | None, total: int = 1000):
        self.stored, self.total, self.asked = stored, total, 0

    def collection_exists(self, name):
        return self.stored is not None

    def count(self, name, exact):
        self.asked += 1
        number = self.stored if name == search.index.EMBEDDINGS_COLLECTION else self.total
        return SimpleNamespace(count=number)


@pytest.fixture
def model_loaded(monkeypatch):
    monkeypatch.setattr(search.embedding, "available", lambda settings: True)
    monkeypatch.setattr(search.embedding, "embed", lambda settings, image: np.ones(3))
    monkeypatch.setattr(search, "_ready_checked_at", -search.READY_CHECK_S)
    monkeypatch.setattr(search, "_ready", False)
    return np.zeros((10, 10, 3), np.uint8)


@pytest.mark.parametrize(
    ("stored", "used"),
    [(None, False), (0, False), (989, False), (990, True), (1000, True)],
    ids=["no-collection", "empty", "just-under-99%", "99%", "all"],
)
def test_artlens_is_used_only_once_nearly_every_artwork_has_a_vector(model_loaded, stored, used, caplog):
    vector = search._embedded(model_loaded, None, CountingQdrant(stored))
    assert (vector is not None) is used
    assert ("so the shortlist uses visual words alone" in caplog.text) is not used


def test_readiness_is_checked_once_a_minute_not_on_every_scan(model_loaded, monkeypatch):
    client = CountingQdrant(1000)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(search, "time", SimpleNamespace(monotonic=lambda: clock.now))
    asked = []
    for now in (100.0, 130.0, 100.0 + search.READY_CHECK_S - 0.001, 100.0 + search.READY_CHECK_S):
        clock.now = now
        search._embedded(model_loaded, None, client)
        asked.append(client.asked)
    assert asked == [2, 2, 2, 4]  # two counts per check: at 100 s, then exactly a minute later


def test_a_model_failure_falls_back_to_words_instead_of_failing_the_scan(model_loaded, monkeypatch, caplog):
    def broken(settings, image):
        raise RuntimeError("onnx says no")

    monkeypatch.setattr(search.embedding, "embed", broken)
    assert search._embedded(model_loaded, None, CountingQdrant(1000)) is None
    assert "RuntimeError" in caplog.text
    assert "onnx says no" not in caplog.text


def test_with_the_model_and_stored_embeddings_the_photo_is_embedded(model_loaded):
    assert list(search._embedded(model_loaded, None, CountingQdrant(1000))) == [1, 1, 1]


def test_with_artlens_a_well_lit_low_detail_miss_still_gets_the_small_reference_pass(monkeypatch):
    calls = []
    small = Result(status="match", confidence=1.0, artwork_id="s", route="lowres")
    monkeypatch.setattr(search, "decode", lambda data: artwork(36, (600, 500)))
    monkeypatch.setattr(search, "_embedded", lambda image, settings, client: np.ones(4))
    monkeypatch.setattr(search, "_fast_on", lambda settings: False)
    monkeypatch.setattr(search, "light_range", lambda image: 255.0)
    monkeypatch.setattr(search, "_search", lambda *a, **kw: calls.append("search") or NOTHING)
    monkeypatch.setattr(search, "_exact_match", lambda *a: None)
    monkeypatch.setattr(search, "LOWRES_GATE_POINTS", 10**6)
    monkeypatch.setattr(search, "_lowres", lambda *a: calls.append("lowres") or small)
    assert search.search(b"x", None, None, None) == small
    assert calls == ["search", "search", "lowres"]


def test_an_unanswered_readiness_check_falls_back_to_words(model_loaded, caplog):
    class Down(CountingQdrant):
        def count(self, name, exact):
            raise TimeoutError("qdrant slow")

    assert search._embedded(model_loaded, None, Down(1000)) is None
    assert "TimeoutError" in caplog.text


def test_an_exact_copy_the_fast_path_does_not_answer_is_found_by_phash(monkeypatch):
    # ArtLens-1 now runs before the fingerprint (#269), so an exact copy is embedded too; when
    # the fast path is not sure, pHash still answers it before any search.
    exact = Result(status="match", confidence=1.0, artwork_id="met:1", route="phash")
    monkeypatch.setattr(search, "decode", lambda data: artwork(44, (300, 260)))
    monkeypatch.setattr(search, "_embedded", lambda *a: np.ones(4))
    monkeypatch.setattr(search, "_fast_on", lambda settings: True)
    monkeypatch.setattr(search, "_fast", lambda vector, client: None)
    monkeypatch.setattr(search, "_exact_match", lambda *a: exact)
    monkeypatch.setattr(search, "_search", lambda *a, **kw: pytest.fail("searched past an exact copy"))
    assert search.search(b"x", None, None, None) is exact


def test_without_a_phash_match_the_vector_reaches_the_search_and_phash_is_not_checked_twice(monkeypatch):
    vector = np.ones(4, np.float32)
    seen = []
    monkeypatch.setattr(search, "decode", lambda data: artwork(45, (300, 260)))
    monkeypatch.setattr(search, "_embedded", lambda *a: vector)
    monkeypatch.setattr(search, "_fast_on", lambda settings: False)
    monkeypatch.setattr(search, "_exact_match", lambda *a: None)
    monkeypatch.setattr(search, "_search", lambda *a, **kw: seen.append((a[6], kw)) or MATCH)
    assert search.search(b"x", None, None, None) is MATCH
    assert seen[0][0] is vector and seen[0][1] == {"phash_checked": True}


def test_a_phash_hit_that_geometry_rejects_is_not_a_match(monkeypatch):
    verified = []
    monkeypatch.setattr(search.index, "phash_lookup", lambda cache, value: ["met:1"])
    monkeypatch.setattr(search, "_verified", lambda settings, print_, ids, scores: verified.append(ids) or [])
    assert search._exact_match(None, None, SimpleNamespace(phash=1), search.VERIFY_TOP) is None
    assert verified == [["met:1"]]


@pytest.mark.parametrize("checked", [True, False], ids=["already-checked", "not-yet"])
def test_the_search_looks_up_the_phash_only_when_not_already_checked(monkeypatch, checked):
    lookups = []
    monkeypatch.setattr(search.index, "phash_lookup", lambda cache, value: lookups.append(value) or [])
    monkeypatch.setattr(search, "_vocabulary", lambda settings: None)
    monkeypatch.setattr(search.index, "search_vectors", lambda client, print_, top: [])
    print_ = SimpleNamespace(phash=7, descriptors=np.zeros((0, 128), np.float32))
    result = search._search(None, None, None, None, search.VERIFY_TOP, print_, phash_checked=checked)
    assert result.status == "no_match"
    assert lookups == ([] if checked else [7])


def test_a_verified_phash_hit_is_a_match_checked_no_deeper_than_asked(monkeypatch):
    asked = []
    hit = search.Candidate("met:1", search.MATCH_INLIERS, 0.0)
    monkeypatch.setattr(search.index, "phash_lookup", lambda cache, value: [f"met:{n}" for n in range(1, 9)])

    def verified(settings, print_, ids, scores):
        asked.append(list(ids))
        return [hit]

    monkeypatch.setattr(search, "_verified", verified)
    result = search._exact_match(None, None, SimpleNamespace(phash=1), 3)
    assert (result.status, result.artwork_id, result.route) == ("match", "met:1", "phash")
    assert asked == [["met:1", "met:2", "met:3"]]


def test_no_phash_hit_is_no_exact_match_and_nothing_is_verified(monkeypatch):
    monkeypatch.setattr(search.index, "phash_lookup", lambda cache, value: [])
    monkeypatch.setattr(search, "_verified", lambda *a: pytest.fail("verified with no hit"))
    assert search._exact_match(None, None, SimpleNamespace(phash=1), search.VERIFY_TOP) is None


# ---------- faint catalogue artworks (#323) ----------


def _faint_sketch(seed: int = 0):
    """Pale grey strokes on cream paper: a pencil sketch that barely registers."""
    import cv2
    import numpy as np

    rng = np.random.default_rng(seed)
    paper = np.full((600, 800, 3), (214, 226, 232), np.uint8)
    for _ in range(400):
        x, y = rng.integers(0, 800), rng.integers(0, 600)
        end = (int(x + rng.integers(-40, 40)), int(y + rng.integers(-40, 40)))
        cv2.line(paper, (int(x), int(y)), end, (200, 211, 217), 1, cv2.LINE_AA)
    return paper


def _busy_painting(seed: int = 0):
    import numpy as np

    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (600, 800, 3), np.uint8)


def test_a_faint_sketch_is_stored_with_enough_points_to_match():
    from artlens_ai.fingerprint import fingerprint
    from artlens_ai.search import FAINT_KEYPOINTS, with_faint_lines_lifted

    sketch = _faint_sketch()
    assert len(fingerprint(sketch).keypoints) < FAINT_KEYPOINTS
    assert len(with_faint_lines_lifted(sketch).keypoints) >= FAINT_KEYPOINTS


def test_a_faint_sketch_keeps_its_phash_skeleton_and_palette():
    import numpy as np
    from artlens_ai.fingerprint import fingerprint
    from artlens_ai.search import with_faint_lines_lifted

    sketch = _faint_sketch()
    plain, lifted = fingerprint(sketch), with_faint_lines_lifted(sketch)
    assert lifted.phash == plain.phash
    assert np.array_equal(lifted.skeleton, plain.skeleton)
    assert np.array_equal(lifted.palette, plain.palette)
    assert lifted.size == plain.size
    assert len(lifted.keypoints) == len(lifted.descriptors)


def test_an_artwork_with_enough_points_is_stored_as_before():
    import numpy as np
    from artlens_ai.fingerprint import fingerprint
    from artlens_ai.search import with_faint_lines_lifted

    painting = _busy_painting()
    plain, stored = fingerprint(painting), with_faint_lines_lifted(painting)
    assert np.array_equal(stored.keypoints, plain.keypoints)
    assert np.array_equal(stored.descriptors, plain.descriptors)


def test_a_blank_image_is_stored_as_before():
    import numpy as np
    from artlens_ai.search import with_faint_lines_lifted

    blank = np.full((300, 400, 3), 200, np.uint8)
    assert len(with_faint_lines_lifted(blank).keypoints) == 0


def test_fingerprint_file_lifts_a_faint_sketch(tmp_path):
    import cv2
    from artlens_ai.search import FAINT_KEYPOINTS, fingerprint_file

    path = tmp_path / "sketch.jpg"
    cv2.imwrite(str(path), _faint_sketch(), [cv2.IMWRITE_JPEG_QUALITY, 95])
    assert len(fingerprint_file(path).keypoints) >= FAINT_KEYPOINTS


def _phone_photo(image):
    import cv2
    import numpy as np

    height, width = image.shape[:2]
    corners = np.float32([[30, 20], [width - 10, 40], [width - 40, height - 15], [15, height - 30]])
    matrix = cv2.getPerspectiveTransform(np.float32([[0, 0], [width, 0], [width, height], [0, height]]), corners)
    return cv2.warpPerspective(image, matrix, (width, height), borderMode=cv2.BORDER_REPLICATE)


def _inliers(photo, stored) -> int:
    from artlens_ai.fingerprint import QUERY_KEYPOINTS, fingerprint
    from artlens_ai.search import even_out_light
    from artlens_ai.verify import verify

    query = fingerprint(even_out_light(photo), QUERY_KEYPOINTS)
    return verify(
        query.keypoints, query.descriptors, stored.keypoints, stored.descriptors, query.size, stored.size
    ).inliers


def test_a_phone_photo_of_a_faint_sketch_matches_only_the_lifted_reference():
    from artlens_ai.fingerprint import fingerprint
    from artlens_ai.search import MATCH_INLIERS, with_faint_lines_lifted

    sketch = _faint_sketch()
    photo = _phone_photo(sketch)
    assert _inliers(photo, fingerprint(sketch)) < MATCH_INLIERS
    assert _inliers(photo, with_faint_lines_lifted(sketch)) >= MATCH_INLIERS


def test_a_lifted_reference_does_not_match_a_different_faint_sketch():
    from artlens_ai.search import CANDIDATE_INLIERS, with_faint_lines_lifted

    other = _phone_photo(_faint_sketch(seed=1))
    assert _inliers(other, with_faint_lines_lifted(_faint_sketch(seed=0))) < CANDIDATE_INLIERS


def _with_points(monkeypatch, plain: int, lifted: int):
    """Make the plain pass find `plain` keypoints and the lifted pass `lifted`."""
    import numpy as np
    from artlens_ai import fingerprint as fp
    from artlens_ai import search

    def fake(count):
        return np.zeros((count, 2), np.float32), np.zeros((count, 128), np.uint8)

    monkeypatch.setattr(fp, "keypoints", lambda image, limit=fp.MAX_KEYPOINTS: fake(plain))
    monkeypatch.setattr(search, "keypoints", lambda image, limit=fp.MAX_KEYPOINTS: fake(lifted))


def test_the_plain_print_is_kept_when_lifting_finds_fewer_points(monkeypatch):
    from artlens_ai.search import with_faint_lines_lifted

    _with_points(monkeypatch, plain=40, lifted=10)
    assert len(with_faint_lines_lifted(_busy_painting()).keypoints) == 40


def test_an_artwork_just_below_the_faint_line_is_lifted(monkeypatch):
    from artlens_ai.search import FAINT_KEYPOINTS, with_faint_lines_lifted

    _with_points(monkeypatch, plain=FAINT_KEYPOINTS - 1, lifted=900)
    assert len(with_faint_lines_lifted(_busy_painting()).keypoints) == 900


def test_an_artwork_at_the_faint_line_is_not_lifted(monkeypatch):
    from artlens_ai.search import FAINT_KEYPOINTS, with_faint_lines_lifted

    _with_points(monkeypatch, plain=FAINT_KEYPOINTS, lifted=900)
    assert len(with_faint_lines_lifted(_busy_painting()).keypoints) == FAINT_KEYPOINTS


# ---------- ArtLens-1 crop vectors (#268) ----------


def test_crop_hits_are_added_after_the_whole_image_shortlist_which_stays_whole(monkeypatch):
    whole = [(f"w{n}", 0.5) for n in range(10)]
    monkeypatch.setattr(search.index, "search_crops", lambda client, vector, limit: [("c", 0.9), ("w3", 0.95)])
    assert search._with_crop_hits(None, None, whole) == [*whole, ("c", 0.9)]


def test_a_failed_crop_search_keeps_the_whole_image_shortlist_and_stops_using_crops(monkeypatch, caplog):
    def down(client, vector, limit):
        raise ConnectionError("qdrant down")

    monkeypatch.setattr(search.index, "search_crops", down)
    monkeypatch.setattr(search, "_crops_ready_now", True)
    whole = [("w", 0.5)]
    assert search._with_crop_hits(None, None, whole) == whole
    assert search._crops_ready_now is False
    assert "crop search failed (ConnectionError)" in caplog.text


@pytest.fixture
def with_crops(with_artlens, monkeypatch):
    """Crop vectors built: search_crops answers from `client.crop_hits`."""

    def fake_search_crops(client, vector, limit):
        with_artlens.asked.append(("crops", limit))
        return client.crop_hits[:limit]

    monkeypatch.setattr(search.index, "search_crops", fake_search_crops)
    monkeypatch.setattr(search, "_crops_ready", lambda client: True)
    return with_artlens


def test_an_artwork_only_its_crops_find_is_shortlisted_and_proven_by_geometry(with_crops):
    image = artwork(44, (600, 500))
    register(with_crops.stored, "met:1", image)
    words = [(f"met:decoy{n}", 0.9) for n in range(30)]
    client = artlens_client(words, [(f"met:far{n}", 0.5) for n in range(10)])
    client.crop_hits = [("met:1", 0.8)]
    result = run_search(jpeg(image), CROPS_ONLY, client, FakeValkey())
    assert (result.status, result.artwork_id) == ("match", "met:1")
    assert ("crops", search.EMBEDDING_TOP) in with_crops.asked


def test_with_crops_switched_off_only_the_whole_image_is_searched(with_crops):
    image = artwork(45, (600, 500))
    register(with_crops.stored, "met:1", image)
    words = [(f"met:decoy{n}", 0.9) for n in range(30)]
    client = artlens_client(words, [(f"met:far{n}", 0.5) for n in range(10)])
    client.crop_hits = [("met:1", 0.8)]
    result = run_search(jpeg(image), SimpleNamespace(crop_embeddings=False, steep_angle=False), client, FakeValkey())
    assert all(kind != "crops" for kind, _ in with_crops.asked)
    assert result.artwork_id != "met:1"


def test_a_crop_found_artwork_that_geometry_rejects_is_never_a_match(with_crops):
    register(with_crops.stored, "met:other", artwork(46, (600, 500)))
    client = artlens_client([], [])
    client.crop_hits = [("met:other", 0.99)]
    result = run_search(jpeg(artwork(47, (600, 500))), CROPS_ONLY, client, FakeValkey())
    assert result.status == "no_match"


def test_ten_higher_scoring_crop_hits_do_not_push_out_the_right_whole_image_hit(with_crops):
    image = artwork(48, (600, 500))
    register(with_crops.stored, "met:1", image)
    client = artlens_client([], [("met:1", 0.4)])
    client.crop_hits = [(f"met:busy{n}", 0.9) for n in range(10)]
    result = run_search(jpeg(image), CROPS_ONLY, client, FakeValkey())
    assert (result.status, result.artwork_id) == ("match", "met:1")


def test_a_crop_search_that_fails_mid_scan_still_finds_the_artwork(with_crops, monkeypatch):
    image = artwork(49, (600, 500))
    register(with_crops.stored, "met:1", image)

    def down(client, vector, limit):
        raise ConnectionError("qdrant down")

    monkeypatch.setattr(search.index, "search_crops", down)
    client = artlens_client([], [("met:1", 0.4)])
    result = run_search(jpeg(image), CROPS_ONLY, client, FakeValkey())
    assert (result.status, result.artwork_id) == ("match", "met:1")


class _Counts:
    """A Qdrant stand-in for the readiness check: point counts per collection."""

    def __init__(self, counts: dict[str, int]):
        self.counts = counts

    def collection_exists(self, name):
        return name in self.counts

    def count(self, name, exact=True):
        return SimpleNamespace(count=self.counts[name])


@pytest.fixture
def fresh_crop_check(monkeypatch):
    monkeypatch.setattr(search, "_crops_checked_at", -search.READY_CHECK_S)
    monkeypatch.setattr(search, "_crops_ready_now", False)


def test_crops_are_used_once_nearly_every_artwork_has_them(fresh_crop_check):
    full = 100 * search.crops.CROP_COUNT
    client = _Counts({search.index.EMBEDDINGS_COLLECTION: 100, search.index.CROPS_COLLECTION: full})
    assert search._crops_ready(client) is True


def test_crops_wait_while_the_build_is_partway_and_say_so(fresh_crop_check, caplog):
    half = 50 * search.crops.CROP_COUNT
    client = _Counts({search.index.EMBEDDINGS_COLLECTION: 100, search.index.CROPS_COLLECTION: half})
    assert search._crops_ready(client) is False
    assert "crops of 50 of 100 artworks" in caplog.text


def test_crops_are_counted_against_the_artworks_with_an_artlens_vector(fresh_crop_check):
    full = 100 * search.crops.CROP_COUNT
    client = _Counts(
        {search.index.COLLECTION: 120, search.index.EMBEDDINGS_COLLECTION: 100, search.index.CROPS_COLLECTION: full}
    )
    assert search._crops_ready(client) is True


def test_crops_are_not_used_before_their_collection_exists(fresh_crop_check):
    assert search._crops_ready(_Counts({search.index.EMBEDDINGS_COLLECTION: 100})) is False


def test_an_unanswered_crop_check_falls_back_to_whole_images(fresh_crop_check):
    class Down:
        def collection_exists(self, name):
            raise ConnectionError("qdrant down")

    assert search._crops_ready(Down()) is False


def test_the_crop_check_is_cached_for_a_minute(fresh_crop_check):
    full = 100 * search.crops.CROP_COUNT
    client = _Counts({search.index.EMBEDDINGS_COLLECTION: 100, search.index.CROPS_COLLECTION: full})
    assert search._crops_ready(client) is True
    client.counts[search.index.CROPS_COLLECTION] = 0
    assert search._crops_ready(client) is True


# ---------- ArtLens-1 confident fast path (#269) ----------


class _Nearest:
    """A Qdrant stand-in answering the whole-image search with fixed scores."""

    def __init__(self, nearest):
        self.nearest = nearest
        self.asked = []

    def query_points(self, collection, query, limit):
        self.asked.append((collection, limit))
        return SimpleNamespace(
            points=[SimpleNamespace(payload={"artwork_id": a}, score=s) for a, s in self.nearest[:limit]]
        )


def _sure(similarity=search.FAST_SIMILARITY, margin=search.FAST_MARGIN):
    return _Nearest([("met:1", similarity), ("met:2", round(similarity - margin, 6))])


def test_a_sure_pick_at_both_thresholds_answers_at_once():
    result = search._fast(np.ones(4), _sure())
    assert (result.status, result.artwork_id, result.route) == ("match", "met:1", "artlens_fast")
    assert result.confidence == search.STRONG_CONFIDENCE  # as a strong SIFT match, not the raw similarity
    assert result.region is None  # nothing was matched geometrically


def test_just_below_the_similarity_threshold_takes_the_full_check():
    assert search._fast(np.ones(4), _sure(similarity=search.FAST_SIMILARITY - 0.001)) is None


def test_just_below_the_margin_threshold_takes_the_full_check():
    assert search._fast(np.ones(4), _sure(margin=search.FAST_MARGIN - 0.001)) is None


def test_a_duplicate_record_counts_as_a_rival_so_the_path_is_stricter():
    client = _Nearest([("aic:1", 0.95), ("aic:1-copy", 0.94)])
    assert search._fast(np.ones(4), client) is None


def test_without_a_rival_the_margin_is_unknown_so_the_full_check_runs():
    assert search._fast(np.ones(4), _Nearest([("met:1", 0.99)])) is None


def test_a_failed_fast_search_falls_back_to_the_full_check(caplog):
    class Down:
        def query_points(self, *args, **kwargs):
            raise ConnectionError("qdrant down")

    assert search._fast(np.ones(4), Down()) is None
    assert "fast path failed (ConnectionError)" in caplog.text


@pytest.fixture
def fast_scan(monkeypatch):
    """search() with ArtLens-1 on; records whether the full check ran."""
    full = []
    monkeypatch.setattr(search, "decode", lambda data: np.zeros((10, 10, 3), np.uint8))
    monkeypatch.setattr(search, "_embedded", lambda image, settings, client: np.ones(4))
    monkeypatch.setattr(search, "fingerprint", lambda image, count: full.append("fingerprint") or pytest.fail("full"))
    return full


def test_a_sure_scan_skips_the_fingerprint_words_and_sift(fast_scan):
    result = search.search(b"x", SimpleNamespace(fast_path=True), _sure(similarity=0.9), None)
    assert (result.status, result.route) == ("match", "artlens_fast")
    assert fast_scan == []


def test_with_the_switch_off_a_sure_scan_still_takes_the_full_check(fast_scan):
    with pytest.raises(pytest.fail.Exception):
        search.search(b"x", SimpleNamespace(fast_path=False), _sure(similarity=0.9), None)
    assert fast_scan == ["fingerprint"]


def test_an_unsure_scan_takes_the_full_check(fast_scan):
    with pytest.raises(pytest.fail.Exception):
        search.search(b"x", SimpleNamespace(fast_path=True), _sure(similarity=0.7), None)
    assert fast_scan == ["fingerprint"]


def test_every_fast_check_logs_its_similarity_and_margin(caplog):
    with caplog.at_level(logging.INFO, logger=search.logger.name):
        search._fast(np.ones(4), _sure(similarity=0.9))
        search._fast(np.ones(4), _sure(similarity=0.7))
    assert "answered: similarity 0.900, margin 0.150" in caplog.text
    assert "passed: similarity 0.700, margin 0.150" in caplog.text


def _settings_from_env():
    from artlens_ai.settings import Settings

    return Settings(_env_file=None, postgres_db="t", api_postgres_password="t", valkey_password="t", qdrant_api_key="t")


def test_the_fast_path_is_on_by_default(monkeypatch):
    monkeypatch.delenv("FAST_PATH", raising=False)
    assert search._fast_on(_settings_from_env()) is True


def test_fast_path_false_in_the_environment_rolls_it_back(monkeypatch, fast_scan):
    monkeypatch.setenv("FAST_PATH", "false")
    settings = _settings_from_env()
    assert search._fast_on(settings) is False
    with pytest.raises(pytest.fail.Exception):
        search.search(b"x", settings, _sure(similarity=0.9), None)
    assert fast_scan == ["fingerprint"]


def test_without_an_artlens_vector_the_fast_path_is_never_asked(fast_scan, monkeypatch):
    monkeypatch.setattr(search, "_embedded", lambda image, settings, client: None)
    monkeypatch.setattr(search, "_fast", lambda vector, client: pytest.fail("fast path asked without a vector"))
    with pytest.raises(pytest.fail.Exception, match="full"):
        search.search(b"x", SimpleNamespace(fast_path=True), None, None)
    assert fast_scan == ["fingerprint"]


def test_many_inliers_on_one_small_mark_are_not_evidence(geometry, monkeypatch):
    # Two different drawings with the same collector's stamp (#564).
    geometry.proofs.update({"a": (search.SURE_INLIERS, 0.9)})
    narrow = SimpleNamespace(inliers=search.SURE_INLIERS, region=None, spread=search.MIN_SPREAD - 0.001)
    monkeypatch.setattr(search, "verify", lambda *_: narrow)
    assert search._decide(geometry.run(["a"]), "words").status == "no_match"
    narrow.spread = search.MIN_SPREAD
    assert search._decide(geometry.run(["a"]), "words").status == "match"


STEEP_MATCH = Result(status="match", confidence=0.6, artwork_id="side", route="words+artlens")


@pytest.fixture
def steep_scan(gated, monkeypatch):
    """A scan nothing else answered; `answers` are the two usual tries, then the stretched photo's."""

    def arrange(*answers, light=search.LIGHT_GATE):
        tries = gated(np.ones(4), light, answers)
        monkeypatch.setattr(search, "_stretched", lambda image: "stretched")
        return tries

    return arrange


def test_a_photo_nothing_else_matched_is_tried_as_one_from_the_side(steep_scan):
    tries = steep_scan(NOTHING, NOTHING, STEEP_MATCH)
    result = search.search(b"x", SimpleNamespace(steep_angle=True), None, None)
    assert (result.status, result.artwork_id, result.route) == ("match", "side", "words+artlens+steep")
    assert [t[0] for t in tries] == ["original", "original", "stretched"]
    assert tries[2][1] == search.RETRY_VERIFY_TOP and tries[2][3] is True


def test_artlens_alone_never_answers_for_a_stretched_photo(steep_scan, monkeypatch):
    # Its gates were not measured on stretched photos, so geometry must prove the match.
    steep_scan(NOTHING, NOTHING, NOTHING)
    asked = []
    monkeypatch.setattr(search, "_fast_on", lambda settings: True)
    monkeypatch.setattr(search, "_fast", lambda vector, client: asked.append("fast"))
    assert search.search(b"x", SimpleNamespace(steep_angle=True), None, None) == NOTHING
    assert asked == ["fast"]  # once, for the photo as it is


def test_a_steep_match_wins_over_an_earlier_not_sure(steep_scan):
    unsure = Result(status="candidates", confidence=0.2, route="words")
    steep_scan(unsure, NOTHING, STEEP_MATCH)
    assert search.search(b"x", SimpleNamespace(steep_angle=True), None, None).artwork_id == "side"


def test_a_small_reference_match_needs_no_steep_try(steep_scan, monkeypatch):
    tries = steep_scan(NOTHING, NOTHING)
    small = Result(status="match", confidence=0.5, artwork_id="small", route="lowres")
    monkeypatch.setattr(search, "LOWRES_GATE_POINTS", 10**6)
    monkeypatch.setattr(search, "_lowres", lambda *a: small)
    assert search.search(b"x", SimpleNamespace(steep_angle=True), None, None) is small
    assert len(tries) == 2


def test_the_steep_try_is_timed_as_its_own_stage(steep_scan):
    steep_scan(NOTHING, NOTHING, STEEP_MATCH)
    with search.timing.collect() as stages:
        search.search(b"x", SimpleNamespace(steep_angle=True), None, None)
    assert "steep" in stages


def test_a_photo_from_far_to_the_side_matches_only_once_stretched(with_artlens, monkeypatch):
    from artlens_ai import views

    image = artwork(49, (900, 1200))
    register(with_artlens.stored, "met:1", image)
    monkeypatch.setattr(views, "STEEP_DEGREES", (70, 70))
    monkeypatch.setattr(search, "_lowres", lambda *a: None)
    photo = jpeg(views.steep(image, np.random.default_rng(1)))
    client = artlens_client([], [("met:1", 0.5)])
    assert run_search(photo, NO_STEEP, client, FakeValkey()).status != "match"
    found = run_search(photo, SimpleNamespace(steep_angle=True), client, FakeValkey())
    assert (found.status, found.artwork_id) == ("match", "met:1") and found.route.endswith("+steep")


@pytest.mark.parametrize("unsure", [NOTHING, Result(status="candidates", confidence=0.2, route="words")])
def test_an_unsure_steep_try_leaves_the_answer_as_it_was(steep_scan, unsure):
    steep_scan(NOTHING, NOTHING, unsure)
    assert search.search(b"x", SimpleNamespace(steep_angle=True), None, None) == NOTHING


def test_a_scan_that_already_matched_is_never_stretched(steep_scan):
    tries = steep_scan(MATCH)
    assert search.search(b"x", SimpleNamespace(steep_angle=True), None, None) is MATCH
    assert len(tries) == 1


def test_with_the_switch_off_or_no_artlens_vector_there_is_no_steep_try(steep_scan, monkeypatch):
    monkeypatch.setattr(search, "_steep", lambda *a: pytest.fail("steep try ran"))
    steep_scan(NOTHING, NOTHING)
    assert search.search(b"x", SimpleNamespace(steep_angle=False), None, None) == NOTHING
    steep_scan(NOTHING, NOTHING)
    monkeypatch.setattr(search, "_embedded", lambda *a: None)
    assert search.search(b"x", SimpleNamespace(steep_angle=True), None, None) == NOTHING


def test_a_stretched_photo_that_cannot_be_embedded_is_not_searched(monkeypatch):
    monkeypatch.setattr(search, "_embedded", lambda *a: None)
    monkeypatch.setattr(search, "_search", lambda *a, **kw: pytest.fail("searched without a vector"))
    assert search._steep(artwork(2, (300, 400)), None, None, None) is None


def test_the_steep_try_is_on_by_default_and_the_environment_turns_it_off(monkeypatch):
    monkeypatch.delenv("STEEP_ANGLE", raising=False)
    assert search._steep_on(_settings_from_env()) is True
    monkeypatch.setenv("STEEP_ANGLE", "false")
    assert search._steep_on(_settings_from_env()) is False


def test_stretching_keeps_the_middle_and_the_size():
    image = np.zeros((100, 240, 3), np.uint8)
    image[:, 70:170] = 200  # exactly the middle 1/2.4
    stretched = search._stretched(image)
    assert stretched.shape == image.shape
    assert stretched.min() == 200
    for width in (1, 2, 3):
        assert search._stretched(np.zeros((5, width, 3), np.uint8)).shape == (5, width, 3)
