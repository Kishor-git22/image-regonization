import pytest
import sonar_review as sr

PATCH = "@@ -1,2 +1,3 @@\n line one\n-old\n+new two\n+new three\n@@ -10 +11,2 @@\n ctx\n+added"
FILES = [{"filename": "backend/app.py", "patch": PATCH}, {"filename": "img.png"}]


def issue(key="AX1", path="backend/app.py", line=2, **extra):
    return {
        "key": key,
        "component": f"{sr.PROJECT}:{path}",
        "line": line,
        "pr": 7,
        "type": "VULNERABILITY",
        "severity": "MAJOR",
        "rule": "py:S1",
        "message": "Bad",
        **extra,
    }


APP = "artlens-sonarcloud[bot]"


def bot_comment(cid, key, login=sr.ACTIONS_BOT):
    return {"id": cid, "user": {"login": login}, "body": sr.ISSUE_MARKER.format(key=key) + "\nx"}


def test_commentable_lines_are_the_right_side_of_each_hunk():
    assert sr.commentable_lines(FILES) == {"backend/app.py": {1, 2, 3, 11, 12}, "img.png": set()}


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


def test_issues_on_changed_lines_become_comments_the_rest_go_to_the_summary():
    on_diff, off_diff, no_line = issue("A1", line=12), issue("A2", line=50), issue("A3", line=None)
    new, elsewhere, stale = sr.plan_comments([on_diff, off_diff, no_line], sr.commentable_lines(FILES), [])
    assert [(c["path"], c["line"], c["side"]) for c in new] == [("backend/app.py", 12, "RIGHT")]
    assert sr.ISSUE_MARKER.format(key="A1") in new[0]["body"]
    assert elsewhere == [off_diff, no_line]
    assert stale == []


def test_an_issue_already_commented_is_not_posted_again_and_fixed_ones_are_removed():
    existing = [
        bot_comment(1, "A1"),
        bot_comment(2, "GONE"),
        {"id": 3, "user": {"login": "someone"}, "body": sr.ISSUE_MARKER.format(key="GONE")},
    ]
    new, _, stale = sr.plan_comments([issue("A1")], sr.commentable_lines(FILES), existing)
    assert new == []
    assert stale == [2]  # only the bot's own comments are ever deleted


def test_a_malformed_issue_key_is_refused():
    with pytest.raises(ValueError):
        sr.issue_comment(issue("bad key -->"))


def test_issue_links_go_to_sonarcloud_only():
    body = sr.issue_comment(issue("A1", message="see [x](https://evil.example)"))
    links = [part.split(")")[0] for part in body.split("](")[1:]]
    assert links == ["https://sonarcloud.io/project/issues?id=Kishor-git22_image-regonization&pullRequest=7&open=A1"]


@pytest.mark.parametrize(
    ("gate", "issues", "hotspots", "event"),
    [
        ("OK", [], [], "APPROVE"),
        ("ERROR", [], [], "REQUEST_CHANGES"),
        ("OK", [issue()], [], "REQUEST_CHANGES"),
        ("OK", [], [{"key": "H1"}], "REQUEST_CHANGES"),
    ],
)
def test_approve_only_when_the_gate_passed_and_nothing_is_open(gate, issues, hotspots, event):
    assert sr.decide({"status": gate}, issues, hotspots) == event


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


def test_summary_shows_gate_coverage_and_security():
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
        [issue("A2", line=50)],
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
    assert "**Open issues: 2** (1 as comments on the changed lines)" in text
    assert "[HTML report from CI (artifact `coverage-report`)](https://github.com/o/r/actions/runs/1)" in text


def test_summary_without_data_says_na_and_links_no_foreign_run():
    text = sr.summary(7, {"status": "OK"}, {}, [], [], [], [], "https://evil.example/run")
    assert "Quality Gate passed ✅" in text
    assert "**n/a**" in text and "| Security rating | **n/a** | n/a |" in text
    assert "evil.example" not in text


def test_only_sonarcloud_and_github_are_called():
    with pytest.raises(ValueError):
        sr.call("https://evil.example/api")
    with pytest.raises(ValueError):
        sr.call("http://sonarcloud.io/api/x")


def test_the_app_replaces_the_old_bots_comments_and_keeps_its_own():
    existing = [bot_comment(1, "A1", APP), bot_comment(2, "A2"), bot_comment(3, "GONE", APP)]
    new, _, stale = sr.plan_comments([issue("A1"), issue("A2", line=3)], sr.commentable_lines(FILES), existing, APP)
    assert [sr.ISSUE_MARKER.format(key="A2") in c["body"] for c in new] == [True]  # reposted by the app
    assert sorted(stale) == [2, 3]  # the old bot's copy, and the fixed issue


def review(rid, state, login=APP, body=None):
    return {"id": rid, "state": state, "user": {"login": login}, "body": sr.MARKER + "\nx" if body is None else body}


def test_every_earlier_sonarcloud_review_is_dismissed_and_only_the_newest_stays():
    reviews = [
        review(1, "APPROVED", sr.ACTIONS_BOT),  # the review posted before the app existed
        review(2, "CHANGES_REQUESTED"),
        review(3, "DISMISSED"),  # already gone
        review(4, "APPROVED", "a-person"),  # people's reviews are never touched
        review(5, "APPROVED", body="no marker"),
        review(6, "APPROVED"),  # the one just posted
    ]
    assert sr.earlier_reviews(reviews, APP, keep=6) == [1, 2]


@pytest.mark.parametrize("login", ["artlens-sonarcloud[bot]", "github-actions[bot]"])
def test_valid_bot_logins(login):
    assert sr.BOT_SHAPE.fullmatch(login)


@pytest.mark.parametrize("login", ["someone", "x[bot] y", "", "Evil[bot]"])
def test_other_logins_are_refused(login):
    assert not sr.BOT_SHAPE.fullmatch(login)
