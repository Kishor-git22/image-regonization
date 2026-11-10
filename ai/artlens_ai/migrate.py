"""Apply any pending database migrations.

    uv run python -m artlens_ai.migrate

Run before starting the API after a deploy. Safe to re-run: each file is applied once.
"""

import logging

from artlens_ai.db import connect, migrate
from artlens_ai.settings import Settings

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with connect(Settings()) as connection:
        applied = migrate(connection)
    logger.info("applied: %s", ", ".join(applied) if applied else "nothing new")


if __name__ == "__main__":
    main()
