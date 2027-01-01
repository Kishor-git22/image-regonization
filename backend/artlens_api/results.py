"""Test results sent by the test scripts before they are merged (#434), for the public dashboard.

A result is a few numbers and a time: no free text, so nothing written elsewhere can reach the public page.
A model is one of MODELS. Results are kept in one small file, `data/results.json`, for KEEP_DAYS; the
merged history in docs/kpi stays the real record. To take a wrong result down, delete that file.
"""

import fcntl
import json
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

logger = logging.getLogger(__name__)

FILE = "results.json"
LOCK_FILE = ".results.lock"
KEEP_DAYS = 30
KEEP_TESTS = 20
CLOCK_SLACK = timedelta(minutes=10)  # the test computer's clock may run a little ahead

# The models that can be shown, and their names on the website. A new one is added here first.
MODELS = {
    "current": "ArtLens Logic",
    "dinov2-baseline": "DINOv2 baseline",
    "dinov2-strong": "DINOv2 strong",
    "dinov3-strong": "DINOv3 strong",
}

Moment = Annotated[
    str,
    Field(
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
        description="When the test ended, in UTC, exactly as in docs/kpi. At most 30 days ago.",
    ),
]
Photos = Annotated[int, Field(ge=1, le=100_000)]
Count = Annotated[int, Field(ge=0, le=100_000)]
Milliseconds = Annotated[float, Field(gt=0, le=600_000)]


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    at: Moment


class TestResult(_Result):
    """One test run of the app: speed, and for generated photos also how many were recognised."""

    __test__ = False  # not a pytest class

    kind: Literal["test"]
    source: Literal["eval", "phone"] = Field(description="eval: generated photos. phone: real scans from a phone.")
    scans: Photos
    p50_ms: Milliseconds
    p95_ms: Milliseconds
    recall: float | None = Field(default=None, ge=0, le=1, description="Share recognised. Only with eval.")
    wrong: Count | None = Field(default=None, description="Wrong matches. Only with eval.")
    artworks: int | None = Field(default=None, ge=1, le=10_000_000, description="Artworks known. Only with eval.")

    @model_validator(mode="after")
    def _adds_up(self) -> "TestResult":
        if self.p95_ms < self.p50_ms:
            raise ValueError("p95_ms is below p50_ms")
        accuracy = (self.recall, self.wrong, self.artworks)
        if any((value is None) == (self.source == "eval") for value in accuracy):
            raise ValueError("recall, wrong and artworks go with eval, and only with eval")
        if self.wrong is not None and self.wrong > self.scans:
            raise ValueError("more wrong matches than scans")
        return self


class ModelResult(_Result):
    """One model's accuracy test, as in docs/kpi/models."""

    kind: Literal["model"]
    name: Literal[tuple(MODELS)]
    photos: Photos
    right: Count
    sure: Count
    wrong: Count
    unknown_photos: Count
    unknown_wrong: Count
    unseen_photos: Count = Field(description="Photos of artworks the model never saw in training.")
    unseen_right: Count
    verdict: Literal["same", "better", "worse"] | None = Field(description="Against the model in use, if comparable.")
    baseline_at: Moment | None = Field(description="`at` of the test the verdict compares with; null without one.")

    @model_validator(mode="after")
    def _adds_up(self) -> "ModelResult":
        fits = (
            self.sure <= self.right <= self.photos
            and self.unknown_wrong <= self.unknown_photos
            and self.unknown_wrong <= self.wrong <= self.photos - self.right + self.unknown_photos
            and self.unseen_right <= self.unseen_photos <= self.photos
            and self.unseen_right <= self.right
        )
        if not fits:
            raise ValueError("the counts don't add up")
        if (self.verdict is None) != (self.baseline_at is None):
            raise ValueError("verdict and baseline_at go together")
        return self


Result = Annotated[TestResult | ModelResult, Field(discriminator="kind")]
_result = TypeAdapter(Result)


def _when(result: _Result) -> datetime:
    return datetime.strptime(result.at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def is_recent(result: _Result, now: datetime) -> bool:
    """False for a time that doesn't exist, is still to come or is older than results are kept."""
    try:
        return now - timedelta(days=KEEP_DAYS) <= _when(result) <= now + CLOCK_SLACK
    except ValueError:
        return False


def _load(data_dir: Path, now: datetime) -> list[_Result]:
    """The stored results that are still valid and recent, oldest first."""
    try:
        rows = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except ValueError:
        rows = None
    if not isinstance(rows, list):
        logger.error("data/%s can't be read: no unmerged results are shown", FILE)
        return []
    kept = []
    for row in rows:
        try:
            result = _result.validate_python(row)
        except ValidationError:
            continue
        if is_recent(result, now):
            kept.append(result)
    return sorted(kept, key=_when)


def _identity(result: _Result) -> tuple[str, str, str]:
    return result.kind, result.name if isinstance(result, ModelResult) else result.source, result.at


def save(data_dir: Path, result: _Result, now: datetime) -> bool:
    """Store one checked result: the newest per model, and the newest KEEP_TESTS test runs. Sending the
    same result again replaces it. False when newer ones are kept instead."""
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / LOCK_FILE).open("w") as lock:
        # Between all of the API's workers and threads, so none overwrites what another just stored.
        # Closing the file unlocks it, also when the process dies.
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = [row for row in _load(data_dir, now) if _identity(row) != _identity(result)]
        rows = sorted([*rows, result], key=_when)
        models = {row.name: row for row in rows if isinstance(row, ModelResult)}
        kept = [*[row for row in rows if isinstance(row, TestResult)][-KEEP_TESTS:], *models.values()]
        if result not in kept:
            return False
        unfinished = data_dir / f".{FILE}.{os.getpid()}"
        unfinished.write_text(json.dumps([row.model_dump() for row in kept]), encoding="utf-8")
        unfinished.replace(data_dir / FILE)  # in one step, so a reader never sees half a file
        return True


def shown(data_dir: Path, now: datetime) -> list[dict]:
    """What the dashboard gets, oldest first; a model with its name on the website."""
    return [
        row.model_dump() | ({"label": MODELS[row.name]} if isinstance(row, ModelResult) else {})
        for row in _load(data_dir, now)
    ]
