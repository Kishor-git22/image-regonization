"""build_index --refill-cache: Valkey's fast lookup comes back from Qdrant after a restore (#531)."""

import sys
from collections import defaultdict

import pytest
from artlens_ai import build_index, index
from qdrant_client import QdrantClient, models


class Cache:
    """The few Valkey commands the lookup uses, in memory."""

    def __init__(self):
        self.sets = defaultdict(set)
        self.values = {}

    def pipeline(self):
        return self

    def execute(self):
        pass

    def sadd(self, key, member):
        self.sets[key].add(member.encode())

    def hset(self, key, field, value):
        self.values[field] = value.encode()

    def smembers(self, key):
        return self.sets[key]

    def hmget(self, key, fields):
        return [self.values.get(field.decode() if isinstance(field, bytes) else field) for field in fields]


def phash_of(number: int) -> int:
    return (number * 0x9E37_79B9_7F4A_7C15) % 2**64


@pytest.fixture
def restored():
    """A restored Qdrant with more artworks than one page, and an empty Valkey."""
    client = QdrantClient(":memory:")
    client.create_collection(index.COLLECTION, vectors_config=models.VectorParams(size=1, distance=models.Distance.DOT))
    client.upsert(
        index.COLLECTION,
        [
            models.PointStruct(
                id=number, vector=[1.0], payload={"artwork_id": f"met:{number}", "phash": str(phash_of(number))}
            )
            for number in range(1, 1202)
        ],
    )
    return client, Cache()


def test_every_artwork_is_found_again_and_repeating_changes_nothing(restored):
    client, cache = restored
    assert index.phash_lookup(cache, phash_of(1201)) == []
    assert index.refill_phashes(client, cache) == 1201
    for number in (1, 1000, 1001, 1201):
        assert index.phash_lookup(cache, phash_of(number)) == [f"met:{number}"]
    before = dict(cache.sets), dict(cache.values)
    assert index.refill_phashes(client, cache) == 1201
    assert (dict(cache.sets), cache.values) == before


def test_the_command_refills_and_builds_nothing(restored, monkeypatch, caplog):
    client, cache = restored
    monkeypatch.setattr(sys, "argv", ["build_index", "--refill-cache"])
    monkeypatch.setattr(build_index, "Settings", lambda: None)
    monkeypatch.setattr(index, "qdrant", lambda settings: client)
    monkeypatch.setattr(index, "valkey", lambda settings: cache)
    monkeypatch.setattr(build_index, "run", lambda *args: pytest.fail("built the index"))
    with caplog.at_level("INFO"):
        build_index.main()
    assert "1201 artworks" in caplog.text
    assert len(cache.values) == 1201
