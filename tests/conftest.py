"""Shared fixtures for the Maynooth Paper Prep test suite."""

import os
import sys
from pathlib import Path

import pytest
import requests

# Qt has to run headless on CI and on developer machines without a display.
# pytest-qt creates the QApplication lazily, so setting this at import time is
# early enough for the offscreen platform plugin to be picked up.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def read_fixture(name):
    """Return the contents of an HTML fixture stored in tests/fixtures."""
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


@pytest.fixture
def fixture_html():
    """Expose the fixture loader to tests."""
    return read_fixture


@pytest.fixture
def response_factory():
    """Build requests.Response objects without touching the network."""

    def make(status=200, body="", headers=None, url="https://example.test/"):
        response = requests.Response()
        response.status_code = status
        response.headers.update(headers or {})
        response._content = body.encode("utf-8")
        response.url = url
        response.encoding = "utf-8"
        return response

    return make


@pytest.fixture
def scraper_instance(monkeypatch):
    """Return a Scraper backed by a plain requests.Session.

    cloudscraper re-requests pages it mistakes for a Cloudflare challenge,
    which would sidestep the `responses` mocks, so its session is replaced by
    the requests.Session it subclasses. Retry backoff sleeps are disabled so
    the retry tests do not spend 15 seconds waiting.
    """
    import scraper

    monkeypatch.setattr(
        scraper.cloudscraper, "create_scraper", lambda **kwargs: requests.Session()
    )
    monkeypatch.setattr(scraper.time, "sleep", lambda seconds: None)
    return scraper.Scraper()
