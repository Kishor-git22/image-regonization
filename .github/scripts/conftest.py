"""For every test in this folder. ai/tests/conftest.py has the same fixture."""

import pytest


@pytest.fixture(autouse=True)
def nothing_is_sent_to_the_dashboard(monkeypatch):
    """The terminal a test runs in may be set up to send real results (#434). Without this, the tests would
    put their made-up results on the public dashboard. A test of the sending sets both itself."""
    monkeypatch.delenv("ARTLENS_RESULTS_URL", raising=False)
    monkeypatch.delenv("ARTLENS_RESULTS_KEY", raising=False)
