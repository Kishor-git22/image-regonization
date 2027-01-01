"""Time real scans over a throttled connection: 2G/EDGE, 3G and 4G.

    uv run python .github/scripts/network_timing.py --api http://<mac>.local:8000 --photos 5

Needs the API running and a per-install key in ARTLENS_API_KEY, in the environment or .env
(make one with `uv run python -m artlens_ai.api_keys create --label "Network timing"`). Each scan goes through a
local proxy that limits upload and download speed and adds network delay, the way a weak
mobile signal does. The photo is prepared like the app prepares it (768 px, JPEG quality
60), and after a match the small result image (?w=600) is fetched too, as the app does.

Results are printed and added to docs/kpi/network.csv for the KPI report.
"""

import argparse
import asyncio
import contextlib
import csv
import os
import ssl
import statistics
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NETWORK_FILE = ROOT / "docs" / "kpi" / "network.csv"
FIELDS = [
    "at", "date", "profile", "down_kbps", "up_kbps", "rtt_ms", "photos", "upload_kb",
    "failed", "scan_p50_s", "scan_max_s", "result_image_s", "total_p50_s", "target_s", "met",
]  # fmt: skip

# The same limits the app uses (mobile/src/config.ts and images.ts).
APP_LONG_SIDE = 768
APP_JPEG_QUALITY = 60
RESULT_IMAGE_WIDTH = 600
CHUNK = 4096


@dataclass(frozen=True)
class Profile:
    name: str
    down_kbps: int
    up_kbps: int
    rtt_ms: int
    # Photo to result on screen; see docs/MASTER_PLAN.md, "Targets".
    target_s: float | None


PROFILES = {
    "2G": Profile("2G / EDGE", down_kbps=150, up_kbps=100, rtt_ms=500, target_s=12.0),
    "3G": Profile("3G", down_kbps=1000, up_kbps=500, rtt_ms=200, target_s=4.0),
    "4G": Profile("4G", down_kbps=10_000, up_kbps=5_000, rtt_ms=60, target_s=None),
}


class Link:
    """One direction of a slow link: bytes queue up behind each other at `kbps`, then
    arrive `delay` seconds later. Several chunks can be in flight, as on a real network."""

    def __init__(self, kbps: int, delay: float, clock=time.monotonic):
        self.bytes_per_second = kbps * 1000 / 8
        self.delay = delay
        self.clock = clock
        self.free_at = 0.0

    def arrival(self, size: int) -> float:
        """When a chunk of `size` bytes sent now arrives at the far end."""
        start = max(self.clock(), self.free_at)
        self.free_at = start + size / self.bytes_per_second
        return self.free_at + self.delay


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, link: Link) -> None:
    queue: asyncio.Queue = asyncio.Queue()

    async def deliver():
        while True:
            arrive_at, data = await queue.get()
            if data is None:
                break
            await asyncio.sleep(max(0.0, arrive_at - time.monotonic()))
            writer.write(data)
            await writer.drain()
        writer.close()

    sender = asyncio.create_task(deliver())
    try:
        while data := await reader.read(CHUNK):
            await queue.put((link.arrival(len(data)), data))
    finally:
        await queue.put((0.0, None))
        await sender


async def _serve(
    profile: Profile, target_host: str, target_port: int, tls: ssl.SSLContext | None, ready: threading.Event, box: dict
) -> None:
    async def handle(client_reader, client_writer):
        # Opening a connection costs one round trip.
        await asyncio.sleep(profile.rtt_ms / 1000)
        server_reader, server_writer = await asyncio.open_connection(target_host, target_port, ssl=tls)
        one_way = profile.rtt_ms / 2000
        await asyncio.gather(
            _pipe(client_reader, server_writer, Link(profile.up_kbps, one_way)),
            _pipe(server_reader, client_writer, Link(profile.down_kbps, one_way)),
            return_exceptions=True,
        )

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    box["port"] = server.sockets[0].getsockname()[1]
    box["loop"] = asyncio.get_running_loop()
    box["server"] = server
    ready.set()
    async with server:
        # Closed by ThrottledProxy.__exit__.
        with contextlib.suppress(asyncio.CancelledError):
            await server.serve_forever()


class ThrottledProxy:
    """A local proxy to the API with the profile's speed and delay. Use as a context manager.
    With `tls` it speaks HTTPS to the API and checks its certificate; the scans reach the proxy in
    plain HTTP, which never leaves this machine."""

    def __init__(self, profile: Profile, target_host: str, target_port: int, tls: ssl.SSLContext | None = None):
        self.profile, self.target = profile, (target_host, target_port, tls)
        self._box: dict = {}
        self._ready = threading.Event()

    def __enter__(self) -> str:
        thread = threading.Thread(
            target=lambda: asyncio.run(_serve(self.profile, *self.target, self._ready, self._box)), daemon=True
        )
        thread.start()
        if not self._ready.wait(5):
            raise RuntimeError("the throttling proxy did not start")
        return f"http://127.0.0.1:{self._box['port']}"

    def __exit__(self, *_):
        self._box["loop"].call_soon_threadsafe(self._box["server"].close)


def app_photo(path: Path, seed: int = 0, grain: float = 0.0) -> bytes:
    """A catalog image made to look like a phone photo, then prepared the way the app prepares
    one: camera grain and softness (which make a JPEG bigger), 768 px long side, quality 60."""
    import cv2
    import numpy as np
    from artlens_ai import views

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"could not read {path}")
    height, width = image.shape[:2]
    # A phone camera always gives the app more pixels than it sends, so the upload is 768 px.
    scale = APP_LONG_SIDE / max(height, width)
    image = cv2.resize(image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_CUBIC)
    image = views.make(image, "full", seed)
    if grain:
        # Extra sensor grain, as in a dim gallery: it makes the JPEG, and so the upload, bigger.
        noise = np.random.default_rng(seed).normal(0, grain, image.shape)
        image = np.clip(image + noise, 0, 255).astype(np.uint8)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, APP_JPEG_QUALITY])
    if not ok:
        raise ValueError(f"could not encode {path}")
    return encoded.tobytes()


def time_scans(base_url: str, api_key: str, photos: list[bytes], timeout: float = 120.0, host: str = "") -> list[dict]:
    """Scan each photo through `base_url`, then fetch the small result image, timing both.
    `host` is the API's own name: a public server answers only to that, not to the proxy's address."""
    import httpx

    results = []
    headers = {"X-API-Key": api_key} | ({"Host": host} if host else {})
    for photo in photos:
        # A fresh client per scan: a visitor's phone opens a new connection for each scan.
        with httpx.Client(base_url=base_url, headers=headers, timeout=timeout) as client:
            started = time.perf_counter()
            try:
                response = client.post("/v1/scan", files={"image": ("scan.jpg", photo, "image/jpeg")})
                scanned = time.perf_counter()
                response.raise_for_status()
                body = response.json()
                image_s = None
                if body.get("status") == "match":
                    client.get(f"{body['artwork']['image_url']}?w={RESULT_IMAGE_WIDTH}").raise_for_status()
                    image_s = time.perf_counter() - scanned
            except httpx.HTTPError as exc:
                # On a weak network a scan can fail; that is a result to record, not a crash.
                print(f"  a scan failed after {time.perf_counter() - started:.1f} s: {type(exc).__name__}", flush=True)
                results.append({"scan_s": None, "image_s": None, "status": "failed"})
                continue
            results.append({"scan_s": scanned - started, "image_s": image_s, "status": body.get("status")})
    return results


def summarise(profile: Profile, photos: list[bytes], timings: list[dict], now: datetime) -> dict:
    done = [t for t in timings if t["status"] != "failed"]
    failed = len(timings) - len(done)
    scans = [t["scan_s"] for t in done]
    images = [t["image_s"] for t in done if t["image_s"] is not None]
    totals = [t["scan_s"] + (t["image_s"] or 0.0) for t in done]
    total_p50 = statistics.median(totals) if totals else None
    met = (
        ""
        if profile.target_s is None
        else ("yes" if total_p50 is not None and total_p50 <= profile.target_s and not failed else "no")
    )
    return {
        "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "date": now.date().isoformat(),
        "profile": profile.name,
        "down_kbps": profile.down_kbps,
        "up_kbps": profile.up_kbps,
        "rtt_ms": profile.rtt_ms,
        "photos": len(photos),
        "upload_kb": round(statistics.mean(len(p) for p in photos) / 1024),
        "failed": failed,
        "scan_p50_s": round(statistics.median(scans), 2) if scans else "",
        "scan_max_s": round(max(scans), 2) if scans else "",
        "result_image_s": round(statistics.median(images), 2) if images else "",
        "total_p50_s": round(total_p50, 2) if total_p50 is not None else "",
        "target_s": profile.target_s if profile.target_s is not None else "",
        "met": met,
    }


def append_rows(rows: list[dict], path: Path = NETWORK_FILE) -> None:
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        if new:
            writer.writeheader()
        writer.writerows(rows)


# A per-install key issued for this script (there is no shared API key).
KEY_VARIABLE = "ARTLENS_API_KEY"


def _api_key() -> str:
    key = os.environ.get(KEY_VARIABLE)
    if not key and (ROOT / ".env").exists():
        for line in (ROOT / ".env").read_text().splitlines():
            if line.startswith(f"{KEY_VARIABLE}="):
                key = line.partition("=")[2].strip()
    if not key:
        raise SystemExit(
            f"{KEY_VARIABLE} is not set. Make a key with: "
            'uv run python -m artlens_ai.api_keys create --label "Network timing"'
        )
    return key


def _catalog_images(count: int) -> list[Path]:
    folder = ROOT / "data" / "images"
    found = sorted(folder.glob("*/*.jpg"))
    if len(found) < count:
        raise SystemExit(f"need {count} images under {folder}")
    step = len(found) // count
    return found[::step][:count]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", required=True, help="the API's address, for example http://my-mac.local:8000")
    parser.add_argument("--photos", type=int, default=5)
    parser.add_argument("--profiles", nargs="+", default=list(PROFILES), choices=list(PROFILES))
    parser.add_argument("--grain", type=float, default=0.0, help="extra sensor grain (sigma); bigger uploads")
    parser.add_argument("--record", action="store_true", help="add the results to docs/kpi/network.csv")
    arguments = parser.parse_args()
    import httpx

    target = httpx.URL(arguments.api)
    tls = ssl.create_default_context() if target.scheme == "https" else None
    port = target.port or (443 if tls else 80)
    host = target.netloc.decode()
    photos = [app_photo(path, seed, arguments.grain) for seed, path in enumerate(_catalog_images(arguments.photos))]
    key = _api_key()
    now = datetime.now(UTC)
    rows = []
    for name in arguments.profiles:
        profile = PROFILES[name]
        with ThrottledProxy(profile, target.host, port, tls) as proxy:
            row = summarise(profile, photos, time_scans(proxy, key, photos, host=host), now)
        rows.append(row)
        target_text = f" (target {row['target_s']} s: {row['met']})" if row["target_s"] != "" else ""
        print(
            f"{row['profile']:10s} upload {row['upload_kb']} KB  scan p50 {row['scan_p50_s']} s"
            f"  max {row['scan_max_s']} s  result image {row['result_image_s']} s"
            f"  photo to result {row['total_p50_s']} s  failed {row['failed']}{target_text}",
            flush=True,
        )
    if arguments.record:
        append_rows(rows)
        print(f"added to {NETWORK_FILE}")


if __name__ == "__main__":
    main()
