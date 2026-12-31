"""Numbers for Prometheus: how many scans, how they ended and where their time went (#532).

They are served on a port of their own (METRICS_PORT), never by the public API: the proxy in front
forwards only the API's port, so /metrics cannot be reached from the internet. Off unless the port is set.

Every label comes from a short fixed list in this code. No photo, artwork, address, key, install id or
other personal data is ever part of a metric.
"""

import logging
from collections.abc import Callable, Mapping

from prometheus_client import CollectorRegistry, Counter, Histogram, start_http_server

from artlens_api.config import Settings

logger = logging.getLogger(__name__)

# Seconds, closer together where scans usually are (about 0.1 to 1 s).
SCAN_BUCKETS = (0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10, 30)
STEP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10)

registry = CollectorRegistry()
REQUESTS = Counter("artlens_requests", "Finished /v1 requests", ["kind", "status"], registry=registry)
SCANS = Counter("artlens_scans", "Answered scans by result", ["result"], registry=registry)
SCAN_SECONDS = Histogram(
    "artlens_scan_seconds",
    "Time of an answered scan, the photo's upload included",
    ["result"],
    buckets=SCAN_BUCKETS,
    registry=registry,
)
SERVER_SECONDS = Histogram(
    "artlens_scan_server_seconds",
    "Time of an answered scan without the photo's upload: what the server itself took",
    buckets=SCAN_BUCKETS,
    registry=registry,
)
PART_SECONDS = Histogram(
    "artlens_scan_part_seconds",
    "Time of each part of an answered scan (see activity.py); together they are the whole scan",
    ["part"],
    buckets=STEP_BUCKETS,
    registry=registry,
)
STAGE_SECONDS = Histogram(
    "artlens_scan_stage_seconds",
    "Time of each matching stage of an answered scan; some stages contain others",
    ["stage"],
    buckets=STEP_BUCKETS,
    registry=registry,
)

# Prometheus sees a rise only in a number it has seen before, so the ones the alerts and the dashboard
# need exist from the start: otherwise the first failures after a restart would not count.
for _result in ("match", "candidates", "no_match"):
    SCANS.labels(_result)
    SCAN_SECONDS.labels(_result)
for _status in ("200", "500", "503"):
    REQUESTS.labels("scan", _status)


def observe(kind: str, status: int) -> None:
    """Count one finished request. A refused or failed scan is counted here only."""
    REQUESTS.labels(kind, str(status)).inc()


def observe_scan(result: str, elapsed_ms: float, parts: Mapping[str, float], stages: Mapping[str, float]) -> None:
    """Count one answered scan and its times (all in milliseconds)."""
    SCANS.labels(result).inc()
    SCAN_SECONDS.labels(result).observe(elapsed_ms / 1000)
    SERVER_SECONDS.observe(max(0.0, elapsed_ms - parts.get("body", 0.0)) / 1000)
    for part, ms in parts.items():
        PART_SECONDS.labels(part).observe(ms / 1000)
    for stage, ms in stages.items():
        STAGE_SECONDS.labels(stage).observe(ms / 1000)


def serve(settings: Settings) -> Callable[[], None]:
    """Start the private metrics port if it is set. Returns what stops it.

    Scans matter more than their numbers: if the port cannot be opened, the API runs without it.
    """
    if not settings.metrics_port:
        return lambda: None
    try:
        server, thread = start_http_server(settings.metrics_port, addr=settings.metrics_host, registry=registry)
    except OSError as error:
        logger.error("no metrics: cannot open %s:%s (%s)", settings.metrics_host, settings.metrics_port, error)
        return lambda: None
    logger.info("metrics on %s:%s", settings.metrics_host, server.server_port)

    def stop() -> None:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    return stop
