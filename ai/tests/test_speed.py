"""Scan speed rows for docs/kpi/speed.csv, from the API's activity log or an evaluation."""

import csv
import time
from datetime import UTC, datetime

import pytest
from artlens_ai import speed

LOG = "\n".join(
    [
        (
            '2026-12-07 11:13:45 event=error reason="wrong API key" path=scan status=401 ms=82 install='
            'b19 model="iPhone" ip=1.2.3.4'
        ),
        (
            "2026-12-07 11:14:58 event=scan result=match artwork=aic:1 status=200 ms=378 stages=decode:"
            '12,fingerprint:133,words:94 install=b19 model="iPhone 14 Pro Max" app=1.0.0 ip=192.168.68.'
            "102"
        ),
        (
            "2026-12-07 11:15:30 event=scan result=match artwork=met:2 status=200 ms=270 stages=decode:"
            "4,fingerprint:88,words:105 install=b19 ip=192.168.68.102"
        ),
        (
            "2026-12-07 11:28:24 event=scan result=no_match artwork=- status=200 ms=1600 stages=decode:"
            "4,fingerprint:134,words:95,light:409 install=b19"
        ),
        (
            "2026-12-07 11:28:31 event=scan result=candidates artwork=- status=200 ms=1696 stages=finge"
            "rprint:171,words:104,light:465 install=b19"
        ),
        'INFO:     192.168.68.100:56748 - "GET /v1/health HTTP/1.1" 404 Not Found',
        (
            "2026-12-08 09:00:00 event=scan result=match artwork=aic:3 status=200 ms=150 stages=fingerp"
            "rint:60,words:50 install=b19"
        ),
    ]
)
NOW = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "api.log"
    path.write_text(LOG)
    return path


def test_a_scan_line_gives_its_result_time_and_stages_only():
    scan = speed.parse_scan(LOG.splitlines()[1])
    assert scan == {
        "at": "2026-12-07 11:14:58",
        "matched": True,
        "ms": 378,
        "stages": {"decode": 12, "fingerprint": 133, "words": 94},
    }


@pytest.mark.parametrize("line", [LOG.splitlines()[0], LOG.splitlines()[5], "", "event=scan result=match status=200"])
def test_errors_and_other_lines_are_not_scans(line):
    assert speed.parse_scan(line) is None


def test_a_scan_without_stages_still_counts():
    line = "2026-11-12 16:40:03 event=scan result=match artwork=met:4 status=200 ms=342 install=x"
    assert speed.parse_scan(line)["stages"] == {}


def test_only_scans_inside_the_window_are_read(log):
    assert [s["ms"] for s in speed.read_scans(log, "2026-12-07 11:15")] == [270, 1600, 1696, 150]
    assert [s["ms"] for s in speed.read_scans(log, "2026-12-07 11:14", "2026-12-07 11:28")] == [378, 270, 1600, 1696]
    assert [s["ms"] for s in speed.read_scans(log, "2026-12-07 11:14", "2026-12-07 11:28:24")] == [378, 270, 1600]


def test_recognised_and_missed_scans_are_summarised_apart(log):
    row = speed.row("phone", "Live test", speed.read_scans(log, "2026-12-07", "2026-12-07 23:59"), "#239", now=NOW)
    assert (row["at"], row["date"], row["source"], row["ref"]) == (
        "2026-12-07T06:00:00Z",
        "2026-12-07",
        "phone",
        "#239",
    )
    assert (row["scans"], row["matched"]) == ("4", "2")
    assert (row["match_p50_ms"], row["match_p95_ms"]) == ("270", "378")
    assert (row["miss_p50_ms"], row["miss_p95_ms"]) == ("1600", "1696")
    assert (row["all_p50_ms"], row["all_p95_ms"]) == ("1600", "1696")
    assert row["stages_p50"] == "decode:4,fingerprint:134,words:104,light:409"  # nearest rank, as eval


def test_a_session_with_no_misses_leaves_the_miss_columns_empty(log):
    row = speed.row("phone", "x", speed.read_scans(log, "2026-12-07 11:14", "2026-12-07 11:15:59"), now=NOW)
    assert (row["miss_p50_ms"], row["miss_p95_ms"]) == ("", "")


def test_nearest_rank_percentiles_match_the_evaluation():
    assert speed.percentile([], 0.5) is None
    assert speed.percentile([5], 0.95) == 5
    assert speed.percentile([1, 2, 3, 4], 0.5) == 3
    assert speed.percentile(list(range(1, 101)), 0.95) == 95


def test_stages_outside_the_known_order_come_last():
    scans = [{"matched": True, "ms": 1, "stages": {"zeta": 5, "words": 2, "decode": 1}}]
    assert speed.stage_medians(scans) == "decode:1,words:2,zeta:5"


def test_a_row_needs_scans_and_a_known_source():
    with pytest.raises(ValueError, match="no scans"):
        speed.row("phone", "x", [])
    with pytest.raises(ValueError, match="source"):
        speed.row("lab", "x", [{"matched": True, "ms": 1, "stages": {}}])


def test_rows_are_appended_under_one_header(tmp_path, log):
    path = tmp_path / "kpi" / "speed.csv"
    new = speed.row("phone", "A, with a comma", speed.read_scans(log, "2026-12-07"), now=NOW)
    speed.append(new, path)
    speed.append(new | {"what_changed": "B"}, path)
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    assert reader.fieldnames == speed.SPEED_FIELDS
    assert [r["what_changed"] for r in rows] == ["A, with a comma", "B"]


def test_no_key_install_ip_or_device_reaches_the_record(tmp_path, log):
    path = tmp_path / "speed.csv"
    speed.append(speed.row("phone", "x", speed.read_scans(log, "2026-12-07"), now=NOW), path)
    text = path.read_text()
    for private in ("b19", "192.168", "1.2.3.4", "iPhone", "install", "model"):
        assert private not in text


def test_the_command_prints_and_records_a_phone_session(tmp_path, log, monkeypatch, capsys):
    written = []
    monkeypatch.setattr(speed, "append", written.append)
    sent = []
    monkeypatch.setattr(speed.send_result, "send", lambda build: sent.append(build()))
    assert (
        speed.main(
            ["phone", "--since", "2026-12-07 11:14", "--until", "2026-12-07 11:16", "--label", "Tap", "--log", str(log)]
        )
        == 0
    )
    assert [(r["source"], r["what_changed"], r["scans"]) for r in written] == [("phone", "Tap", "2")]
    assert "matched  p50 270 ms  p95 378 ms" in capsys.readouterr().out
    assert [(body["source"], body["scans"], body["at"]) for body in sent] == [("phone", 2, written[0]["at"])]


def test_a_dry_run_records_nothing(log, monkeypatch, capsys):
    monkeypatch.setattr(speed, "append", lambda row: pytest.fail("recorded a dry run"))
    monkeypatch.setattr(speed.send_result, "send", lambda build: pytest.fail("sent a dry run"))
    speed.main(["phone", "--since", "2026-12-07", "--label", "x", "--log", str(log), "--dry-run"])
    out = capsys.readouterr().out
    assert "(5 scans, 3 matched)" in out and "added to" not in out


def test_an_empty_window_is_an_error(log):
    with pytest.raises(SystemExit):
        speed.main(["phone", "--since", "2030-01-01", "--label", "x", "--log", str(log)])


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset (POSIX)")
def test_a_row_is_dated_by_its_last_scan_in_utc(log, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    if time.localtime(0).tm_gmtoff != 19800:
        pytest.skip("no tz database entry for Asia/Kolkata")
    try:
        new = speed.row("phone", "x", speed.read_scans(log, "2026-12-07", "2026-12-07 23:59"))
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    assert (new["at"], new["date"]) == ("2026-12-07T05:58:31Z", "2026-12-07")  # 11:28:31 in India


def test_the_command_records_its_window_for_reproducing_the_row(tmp_path, log, monkeypatch):
    written = []
    monkeypatch.setattr(speed, "append", written.append)
    speed.main(
        ["phone", "--since", "2026-12-07 11:14", "--until", "2026-12-07 11:16", "--label", "x", "--log", str(log)]
    )
    assert written[0]["evidence"] == "activity log api.log, 2026-12-07 11:14 to 2026-12-07 11:16, local time"


def test_stages_are_listed_in_the_order_a_scan_runs_them():
    assert speed.ordered({"light": 1, "zeta": 1, "measure": 1, "decode": 1, "words": 1}) == [
        "decode",
        "measure",
        "words",
        "light",
        "zeta",
    ]


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("2026-12-7 9:05", "2026-12-07 09:05"),
        ("2026-12-07", "2026-12-07"),
        ("2026-12-07 11:16:08", "2026-12-07 11:16:08"),
    ],
)
def test_window_times_are_written_the_way_the_log_writes_them(given, kept):
    assert speed.log_time(given) == kept


def test_a_window_time_that_is_not_a_date_is_refused(log):
    with pytest.raises(SystemExit):
        speed.main(["phone", "--since", "yesterday", "--label", "x", "--log", str(log)])


def test_scans_with_no_time_are_dated_now():
    before = datetime.now(UTC).replace(microsecond=0)
    new = speed.row("phone", "x", [{"matched": True, "ms": 5, "stages": {}}])
    stamp = datetime.strptime(new["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert before <= stamp <= datetime.now(UTC)


@pytest.mark.parametrize(
    ("since", "until", "kept"),
    [
        ("2026-12-07", "2026-12-07", [378, 270, 1600, 1696]),  # a date-only until takes the whole day
        ("2026-12-07 11:15:30", None, [270, 1600, 1696, 150]),  # a scan exactly at since counts
        ("2026-12-07", "2026-12-07 23:59:59", [378, 270, 1600, 1696]),  # the next day is outside
    ],
)
def test_window_edges(log, since, until, kept):
    assert [s["ms"] for s in speed.read_scans(log, since, until)] == kept


def test_a_scan_with_an_unexpected_stage_name_keeps_its_time_without_stages():
    line = "2026-12-07 11:14:58 event=scan result=match artwork=aic:1 status=200 ms=378 stages=low_res:12"
    assert speed.parse_scan(line) == {"at": "2026-12-07 11:14:58", "matched": True, "ms": 378, "stages": {}}
