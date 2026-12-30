"""The other records listed with a match, read from a real database."""

import os

import pytest
from artlens_ai import duplicates
from artlens_ai.catalog import Artwork, upsert
from artlens_ai.db import connect, migrate
from artlens_ai.settings import Settings
from artlens_api import catalog

pytestmark = pytest.mark.skipif(os.getenv("ARTLENS_INTEGRATION") != "1", reason="needs the docker compose services")

TEST_DB = "artlens_related_test"


@pytest.fixture(scope="module")
def related():
    """Ids listed with a match. `pair` is held twice; `left` (also held twice) and `right` are its two halves.
    `solo` is a whole held once, and `corner` a part of it."""
    real = Settings()
    with connect(real) as admin:
        admin.autocommit = True
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
    try:
        with connect(real, dbname=TEST_DB) as connection:
            migrate(connection)
            for name in ("pair", "pair2", "left", "left2", "right", "solo", "corner", "alone"):
                url = "https://images.metmuseum.org/a.jpg"
                upsert(
                    connection,
                    Artwork(source="met", source_id=name, title=name, source_url="u", image_url=url, licence="CC0"),
                )
            groups = duplicates.group([("met:pair", "met:pair2"), ("met:left", "met:left2")])
            parts = duplicates.link_parts(
                [("met:left", "met:pair"), ("met:right", "met:pair2"), ("met:corner", "met:solo")], groups
            )
            duplicates.save(connection, groups, parts)

            def ids(name):
                row = catalog.fetch(connection, [f"met:{name}"])[f"met:{name}"]
                return {other["id"].removeprefix("met:") for other in catalog.related(connection, row)}

            yield ids
    finally:
        with connect(real) as admin:
            admin.autocommit = True
            admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


@pytest.mark.parametrize(
    ("name", "others"),
    [
        ("pair", {"pair2", "left", "left2", "right"}),
        ("left", {"left2", "pair", "pair2"}),  # never "right"
        ("right", {"pair", "pair2"}),  # never "left"
        ("corner", {"solo"}),  # a whole held once has no group
        ("solo", {"corner"}),
        ("alone", set()),
    ],
)
def test_a_part_lists_its_whole_but_not_the_other_part(related, name, others):
    assert related(name) == others
