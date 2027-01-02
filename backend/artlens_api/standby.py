"""InstaBox behind our own server (#711): with STANDBY=true this API answers scans and lets people
browse while our own server can't be reached, and refuses everything that would be saved.

What it answers from is a copy (infra/instabox/backup.sh copy). The next copy replaces this database,
so a key or an upload saved here would be lost without a word. And what was deleted or revoked on our own
server must not live on here, so without a copy, or with one that is too old, nothing under /v1 is answered.
"""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

# Written by artlens_ai.standby_copy once a copy is complete.
COPY_NOTE = "standby.json"
READS = ("GET", "HEAD", "OPTIONS")
# Photos that visitors sent are only on our own server, and so is what was decided about them.
SENT_PHOTOS = "/v1/team/photos"
RETRY_AFTER = {"Retry-After": "600"}
CANT_SAVE = "ArtLens can't save this right now. Try again later."
NO_COPY = "ArtLens is not available right now. Try again in a few minutes."


def copy_is_usable(data_dir: Path, max_age_hours: int) -> bool:
    """Whether a complete copy of our own server's data is here, and young enough to answer from."""
    try:
        taken_at = datetime.fromisoformat(json.loads((data_dir / COPY_NOTE).read_text())["taken_at"])
        return datetime.now(UTC) - taken_at <= timedelta(hours=max_age_hours)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("standby: no usable note about a copy: %s", type(exc).__name__)
        return False


class Standby:
    """Refuses with 503 what a standby server must not do. Passes everything through when it is none.

    `settings` and `data_dir` are functions of the app, asked for each request, so tests can change them."""

    def __init__(self, app, settings, data_dir):
        self.app = app
        self.settings = settings
        self.data_dir = data_dir

    def refusal(self, scope) -> str | None:
        settings = self.settings(scope["app"])
        if not settings.standby:
            return None
        method, path = scope["method"], scope["path"]
        # A list of what is allowed: a new endpoint that saves something is refused without a change here.
        if method not in READS and (method, path) != ("POST", "/v1/scan"):
            return CANT_SAVE
        if path.startswith(SENT_PHOTOS):
            return NO_COPY
        if path.startswith("/v1/") and not copy_is_usable(self.data_dir(scope["app"]), settings.standby_max_age_hours):
            return NO_COPY
        return None

    async def __call__(self, scope, receive, send):
        detail = self.refusal(scope) if scope["type"] == "http" else None
        if detail is None:
            await self.app(scope, receive, send)
            return
        await JSONResponse({"detail": detail}, status_code=503, headers=RETRY_AFTER)(scope, receive, send)
