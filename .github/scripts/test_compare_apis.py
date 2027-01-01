"""The same photos to two APIs: what counts as a difference, and how it ends."""

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import compare_apis as ca

APIS = ("http://first", "http://second")
MATCH = {"status": "match", "confidence": 0.99, "artwork": {"id": "met:1"}, "candidates": []}
WEAK = {"status": "candidates", "confidence": 0.9, "candidates": [{"id": "met:2", "artist": None}]}
NOTHING = {"status": "no_match", "confidence": 0, "candidates": []}
QUERIES = [("met:1", "full", b"a"), ("met:2", "dim", b"b"), ("met:3", "zoomed", b"c")]


def client_with(first: list[dict], second: list[dict], asked: list | None = None) -> httpx.Client:
    left = {"first": iter(first), "second": iter(second)}

    def handle(request):
        if asked is not None:
            asked.append(request.url.host)
        body = next(left[request.url.host])
        return httpx.Response(body.get("code", 200), content=json.dumps(body))

    return httpx.Client(transport=httpx.MockTransport(handle))


def run(first, second, asked=None):
    return ca.compare(client_with(first, second, asked), APIS, QUERIES, pause=0)


def test_the_same_answers_are_reported_as_the_same_whatever_else_the_scan_returns():
    result = run([MATCH, WEAK, NOTHING], [MATCH | {"about": "other text"}, WEAK, NOTHING])
    assert (result["photos"], result["matches"], result["differing"]) == (3, [1, 1], [])
    text = ca.report(result)
    assert "3 answers the same" in text
    assert "| Matches | 1 | 1 |" in text
    assert text.endswith("All matches are the same.")


def test_a_weak_suggestion_that_differs_is_listed_but_is_not_a_different_match():
    result = run([MATCH, WEAK, NOTHING], [MATCH, NOTHING, NOTHING])
    assert not result["matches_differ"]
    assert "2 answers the same" in ca.report(result)
    assert "- met:2 (dim): " in ca.report(result)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (WEAK, WEAK | {"candidates": [{"id": "met:8", "artist": None}]}),
        (NOTHING | {"nearest": {"id": "met:3"}}, NOTHING | {"nearest": {"id": "met:4"}}),
    ],
)
def test_another_suggestion_or_closest_artwork_is_listed(first, second):
    result = run([MATCH, WEAK, first], [MATCH, WEAK, second])
    assert [each[0] for each in result["differing"]] == ["met:3"]
    assert not result["matches_differ"]


@pytest.mark.parametrize("other", [NOTHING, MATCH | {"artwork": {"id": "met:9"}}])
def test_a_lost_or_different_match_is_called_out(other):
    for first, second in ((MATCH, other), (other, MATCH)):
        result = run([first, WEAK, NOTHING], [second, WEAK, NOTHING])
        assert ca.report(result).endswith("A MATCH DIFFERS")


def test_the_apis_take_turns_going_first_and_the_warm_up_is_not_timed():
    asked = []
    result = run([MATCH] * 3, [MATCH] * 3, asked)
    assert asked == ["second", "first", "first", "second", "second", "first"]
    assert [len(side) for side in result["times"]] == [1, 1]


def test_a_refused_scan_stops_the_comparison():
    with pytest.raises(SystemExit, match="http://second answered 429"):
        run([MATCH] * 3, [{"code": 429}])


def test_the_slowest_5_percent():
    assert ca.slowest_5_percent([float(n) for n in range(100)]) == 95
    assert ca.slowest_5_percent([7.0]) == 7


@pytest.mark.parametrize(("second", "code"), [(MATCH, 0), (NOTHING, 1)])
def test_the_command_ends_with_an_error_only_when_a_match_differs(second, code, monkeypatch, capsys):
    client = client_with([MATCH], [second])
    monkeypatch.setenv("ARTLENS_API_KEY", "issued-key")
    monkeypatch.setattr(ca, "photos", lambda count: QUERIES[:1])
    monkeypatch.setattr(httpx, "Client", lambda **_: client)
    monkeypatch.setattr(sys, "argv", ["compare_apis.py", "--first", APIS[0] + "/", "--second", APIS[1]])
    with pytest.raises(SystemExit) as ended:
        ca.main()
    assert ended.value.code == code
    assert "1 generated photos" in capsys.readouterr().out


def test_the_photos_are_the_evaluations_own_and_the_same_every_time(monkeypatch):
    from artlens_ai import eval as evaluation
    from artlens_ai import settings

    monkeypatch.setattr(settings, "Settings", lambda: "settings")
    monkeypatch.setattr(evaluation, "synthetic_queries", lambda *asked: asked)
    assert ca.photos(70) == ("settings", 70, ca.SEED)
