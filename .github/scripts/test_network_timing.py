"""The weak-network timing tool: the throttle, the summary and the KPI file."""

import csv
import http.server
import json
import shutil
import ssl
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import network_timing as nt

NOW = datetime(2026, 11, 13, 14, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_a_link_queues_bytes_behind_each_other_and_adds_the_delay():
    clock = FakeClock()
    link = nt.Link(kbps=80, delay=0.25, clock=clock)  # 10,000 bytes a second
    assert link.arrival(5_000) == pytest.approx(0.5 + 0.25)
    # Sent at the same moment, the next chunk waits for the first to finish.
    assert link.arrival(5_000) == pytest.approx(1.0 + 0.25)
    clock.now = 5.0  # an idle link starts fresh
    assert link.arrival(1_000) == pytest.approx(5.1 + 0.25)


def _timings(*scans, failed=0, image=0.5):
    done = [{"scan_s": s, "image_s": image, "status": "match"} for s in scans]
    return done + [{"scan_s": None, "image_s": None, "status": "failed"}] * failed


def test_a_summary_reports_medians_and_whether_the_target_was_met():
    row = nt.summarise(nt.PROFILES["3G"], [b"x" * 2048] * 3, _timings(1.0, 2.0, 3.0), NOW)
    assert row["upload_kb"] == 2
    assert (row["scan_p50_s"], row["scan_max_s"], row["result_image_s"]) == (2.0, 3.0, 0.5)
    assert (row["total_p50_s"], row["target_s"], row["met"]) == (2.5, 4.0, "yes")


def test_a_slow_median_misses_the_target():
    row = nt.summarise(nt.PROFILES["2G"], [b"x"] * 2, _timings(12.0, 14.0), NOW)
    assert row["met"] == "no"


def test_any_failed_scan_misses_the_target_even_when_the_rest_were_fast():
    row = nt.summarise(nt.PROFILES["3G"], [b"x"] * 3, _timings(1.0, 1.0, failed=1), NOW)
    assert (row["failed"], row["met"]) == (1, "no")


def test_a_run_where_every_scan_failed_is_still_recorded():
    row = nt.summarise(nt.PROFILES["2G"], [b"x"] * 2, _timings(failed=2), NOW)
    assert (row["failed"], row["scan_p50_s"], row["total_p50_s"], row["met"]) == (2, "", "", "no")


def test_a_profile_without_a_target_is_not_judged():
    row = nt.summarise(nt.PROFILES["4G"], [b"x"], _timings(0.3), NOW)
    assert (row["target_s"], row["met"]) == ("", "")


def test_rows_are_appended_with_one_header(tmp_path):
    path = tmp_path / "network.csv"
    row = nt.summarise(nt.PROFILES["3G"], [b"x"], _timings(1.0), NOW)
    nt.append_rows([row], path)
    nt.append_rows([row | {"profile": "again"}], path)
    rows = list(csv.DictReader(path.open()))
    assert [r["profile"] for r in rows] == ["3G", "again"]
    assert list(rows[0]) == nt.FIELDS


def test_a_photo_is_prepared_like_the_app_prepares_it(tmp_path):
    import cv2
    import numpy as np

    path = tmp_path / "art.jpg"
    cv2.imwrite(str(path), np.random.default_rng(0).integers(0, 256, (600, 800, 3), dtype=np.uint8))
    photo = cv2.imdecode(np.frombuffer(nt.app_photo(path), np.uint8), cv2.IMREAD_COLOR)
    assert max(photo.shape[:2]) == nt.APP_LONG_SIDE
    # Extra grain makes the upload bigger, as a dim gallery does.
    assert len(nt.app_photo(path, grain=20)) > len(nt.app_photo(path))


class _Echo(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def test_the_proxy_really_slows_a_transfer_to_the_profiles_speed():
    import httpx

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = nt.Profile("test", down_kbps=800, up_kbps=400, rtt_ms=100, target_s=None)
    payload = b"x" * 20_000  # 0.4 s up at 400 kbit/s, 0.2 s down at 800 kbit/s
    try:
        with nt.ThrottledProxy(profile, "127.0.0.1", server.server_address[1]) as proxy:
            started = time.perf_counter()
            response = httpx.post(f"{proxy}/echo", content=payload, timeout=10)
            took = time.perf_counter() - started
    finally:
        server.shutdown()
    assert response.content == payload
    # Connect (one round trip) + upload + download + two one-way delays: at least 0.8 s.
    assert 0.8 <= took < 3.0


class _Api(http.server.BaseHTTPRequestHandler):
    """A public API: it answers only requests that name it, as Cloudflare does."""

    def _answer(self, body: bytes):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        named = self.headers["Host"] == f"localhost:{self.server.server_address[1]}"
        self.send_response(200 if named else 403)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self._answer(json.dumps({"status": "match", "artwork": {"image_url": "/v1/image"}}).encode())

    def do_GET(self):
        self._answer(b"picture")

    def log_message(self, *_):
        pass


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_scans_reach_an_api_by_its_own_name_with_and_without_https(scheme, monkeypatch, tmp_path, capsys):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    if scheme == "https":
        cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
        subprocess.run(
            [shutil.which("openssl"), "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-keyout", key, "-out", cert],
            check=True, capture_output=True,
        )  # fmt: skip
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        trusting = ssl.create_default_context(cafile=cert)
        monkeypatch.setattr(nt.ssl, "create_default_context", lambda **_: trusting)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ARTLENS_API_KEY", "issued-key")
    monkeypatch.setattr(nt, "_catalog_images", lambda count: [Path("art.jpg")] * count)
    monkeypatch.setattr(nt, "app_photo", lambda path, seed, grain: b"photo")
    url = f"{scheme}://localhost:{server.server_address[1]}"
    monkeypatch.setattr(sys, "argv", ["network_timing.py", "--api", url, "--photos", "2", "--profiles", "4G"])
    try:
        nt.main()
    finally:
        server.shutdown()
    assert "failed 0" in capsys.readouterr().out


def test_the_key_comes_from_artlens_api_key(monkeypatch, tmp_path):
    monkeypatch.setattr(nt, "ROOT", tmp_path)
    monkeypatch.setenv("ARTLENS_API_KEY", "issued-key")
    assert nt._api_key() == "issued-key"


def test_the_key_can_come_from_the_env_file(monkeypatch, tmp_path):
    monkeypatch.setattr(nt, "ROOT", tmp_path)
    monkeypatch.delenv("ARTLENS_API_KEY", raising=False)
    (tmp_path / ".env").write_text("POSTGRES_DB=x\nARTLENS_API_KEY= from-file \n")
    assert nt._api_key() == "from-file"


def test_the_old_shared_api_key_is_not_used(monkeypatch, tmp_path):
    monkeypatch.setattr(nt, "ROOT", tmp_path)
    monkeypatch.delenv("ARTLENS_API_KEY", raising=False)
    monkeypatch.setenv("API_KEY", "old-shared-key")
    (tmp_path / ".env").write_text("API_KEY=old-shared-key\n")
    with pytest.raises(SystemExit, match="ARTLENS_API_KEY is not set"):
        nt._api_key()
