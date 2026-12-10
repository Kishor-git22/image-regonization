from pathlib import Path

import pytest
import sonar_review as sr

APP = "artlens-sonarcloud[bot]"


def issue(key="AX1", path="backend/app.py", line=2, **extra):
    return {
        "key": key,
        "component": f"{sr.PROJECT}:{path}",
        "line": line,
        "type": "VULNERABILITY",
        "severity": "MAJOR",
        "rule": "py:S1",
        "message": "Bad",
        **extra,
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<img src=x onerror=alert(1)>", "&lt;img src=x onerror=alert\\(1\\)&gt;"),
        ("[click](https://evil.example)", "\\[click\\]\\(https://evil\\.example\\)"),
        ("@someone `code` *b*", "\\@someone \\`code\\` \\*b\\*"),
        ("a\nb\x00c", "a b c"),
        (None, ""),
    ],
)
def test_sonarcloud_text_is_posted_as_plain_text(raw, expected):
    assert sr.clean(raw) == expected


def test_long_text_is_cut():
    assert len(sr.clean("x" * 1000)) == sr.TEXT_LIMIT


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("AX1", "https://sonarcloud.io/project/issues?id=Kishor-git22_image-regonization&pullRequest=7&open=AX1"),
        ("bad key -->", "https://sonarcloud.io/project/issues?id=Kishor-git22_image-regonization&pullRequest=7"),
    ],
)
def test_issue_links_go_to_sonarcloud_only_and_malformed_keys_are_dropped(key, expected):
    assert sr.issue_link(7, key) == expected


def comment(cid, login, body):
    return {"id": cid, "user": {"login": login}, "body": body}


def test_the_job_finds_its_own_summary_comment_to_edit_in_place():
    comments = [
        comment(1, "a-person", sr.MARKER),  # someone quoting the marker is not ours
        comment(2, sr.ACTIONS_BOT, "another bot message"),
        comment(3, sr.ACTIONS_BOT, sr.MARKER + "\nold summary"),
    ]
    assert sr.own_summary(comments) == 3
    assert sr.own_summary(comments[:2]) is None


def review(rid, state, login, body=None):
    return {"id": rid, "state": state, "user": {"login": login}, "body": sr.MARKER + "\nx" if body is None else body}


def test_reviews_from_the_earlier_version_are_dismissed_and_nothing_else():
    reviews = [
        review(1, "APPROVED", sr.ACTIONS_BOT),
        review(2, "APPROVED", APP),
        review(3, "CHANGES_REQUESTED", APP),
        review(4, "DISMISSED", APP),  # already gone
        review(5, "APPROVED", "a-person"),  # people's reviews are never touched
        review(6, "APPROVED", APP, body="no marker"),
    ]
    assert sr.old_reviews(reviews) == [1, 2, 3]


def test_inline_issue_comments_from_the_earlier_version_are_removed_and_nothing_else():
    marker = "<!-- sonarcloud-issue:AX1 -->\nx"
    comments = [
        comment(1, APP, marker),
        comment(2, sr.ACTIONS_BOT, marker),
        comment(3, "a-person", marker),
        comment(4, APP, "no marker"),
    ]
    assert sr.old_inline_comments(comments) == [1, 2]


MEASURES = {
    "new_coverage": "87.5",
    "coverage": "93.6",
    "new_lines_to_cover": "40",
    "new_uncovered_lines": "5",
    "new_security_rating": "3.0",
    "security_rating": "1.0",
    "new_vulnerabilities": "1",
    "vulnerabilities": "4",
    "new_security_hotspots": "1",
    "new_security_hotspots_reviewed": "0.0",
    "security_hotspots": "9",
}


def test_summary_shows_gate_coverage_security_and_every_issue():
    gate = {
        "status": "ERROR",
        "conditions": [
            {
                "status": "ERROR",
                "metricKey": "new_security_rating",
                "comparator": "GT",
                "errorThreshold": "1",
                "actualValue": "3",
            }
        ],
    }
    files = [
        {"path": "a.py", "new_coverage": "90.0", "new_uncovered_lines": "1"},
        {"path": "b.py", "new_coverage": "50.0", "new_uncovered_lines": "4"},
        {"path": "c.py"},
    ]
    hotspot = {
        "key": "H1",
        "vulnerabilityProbability": "HIGH",
        "component": f"{sr.PROJECT}:a.py",
        "line": 3,
        "message": "Check this",
    }
    text = sr.summary(
        7,
        gate,
        MEASURES,
        files,
        [issue("A1"), issue("A2", line=50)],
        [hotspot],
        "https://github.com/o/r/actions/runs/1",
    )
    assert text.startswith(sr.MARKER)
    assert "Quality Gate failed ❌" in text
    assert "`new\\_security\\_rating`: 3 (limit GT 1)" in text
    assert "| New code | **87.5%** (5 of 40 new lines not covered) |" in text
    assert "| Whole project | **93.6%** |" in text
    assert text.index("b\\.py") < text.index("a\\.py")  # lowest coverage first; files without a value left out
    assert "c\\.py" not in text
    assert "| Security rating | **C** | A |" in text
    assert "| Vulnerabilities | 1 | 4 |" in text
    assert "| Security hotspots | 1 (0.0% reviewed) | 9 |" in text
    assert "HIGH: a\\.py:3: Check this" in text and "hotspots=H1" in text
    assert "**Open issues: 2**" in text
    assert "MAJOR VULNERABILITY: backend/app\\.py:50: Bad ([open](" in text and "open=A2" in text
    assert "[HTML report from CI (artifact `coverage-report`)](https://github.com/o/r/actions/runs/1)" in text


def test_a_long_issue_list_is_cut_with_a_count():
    issues = [issue(f"K{n}") for n in range(sr.ISSUE_LIMIT + 3)]
    text = sr.summary(7, {"status": "ERROR"}, {}, [], issues, [], "")
    assert text.count("([open](") == sr.ISSUE_LIMIT
    assert "… and 3 more in SonarCloud" in text


def test_summary_without_data_says_na_and_links_no_foreign_run():
    text = sr.summary(7, {"status": "OK"}, {}, [], [], [], "https://evil.example/run")
    assert "Quality Gate passed ✅" in text
    assert "**n/a**" in text and "| Security rating | **n/a** | n/a |" in text
    assert "evil.example" not in text


def test_only_sonarcloud_and_github_are_called():
    with pytest.raises(ValueError):
        sr.call("https://evil.example/api")
    with pytest.raises(ValueError):
        sr.call("http://sonarcloud.io/api/x")


def test_the_job_never_approves_or_requests_changes():
    text = Path(sr.__file__).read_text(encoding="utf-8")
    assert '"event": "APPROVE"' not in text and "REQUEST_CHANGES" not in text
    assert '/reviews", token, "POST"' not in text
