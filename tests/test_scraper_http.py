"""Tests for Scraper._request_with_retry."""

import threading
import time

import pytest
import requests
import responses
from cloudscraper.exceptions import CloudflareChallengeError

import scraper

BASE_URL = "https://www.maynoothuniversity.ie/library/exam-papers"
# Captured at import, before the scraper_instance fixture disables sleeping.
REAL_SLEEP = time.sleep


class RecordingSession:
    """Minimal stand-in for a requests.Session that records its calls."""

    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.response

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.response


@responses.activate
def test_returns_the_first_successful_response(scraper_instance):
    responses.add(responses.GET, BASE_URL, body="ok")

    response, error = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response.status_code == 200
    assert response.text == "ok"
    assert error is None
    assert len(responses.calls) == 1


@responses.activate
def test_retries_a_server_error_then_succeeds(scraper_instance, monkeypatch):
    delays = []
    monkeypatch.setattr(scraper.time, "sleep", delays.append)
    attempts = {"count": 0}

    def callback(request):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return (503, {}, "unavailable")
        return (200, {}, "recovered")

    responses.add_callback(responses.GET, BASE_URL, callback)

    response, error = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response.status_code == 200
    assert response.text == "recovered"
    assert error is None
    assert attempts["count"] == 2
    assert delays == [scraper.LOGIN_BACKOFF_SECONDS]


@responses.activate
def test_retries_a_blocked_response_then_succeeds(scraper_instance, monkeypatch):
    delays = []
    monkeypatch.setattr(scraper.time, "sleep", delays.append)
    attempts = {"count": 0}

    def callback(request):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return (403, {"Server": "cloudflare"}, "blocked")
        return (200, {}, "allowed")

    responses.add_callback(responses.GET, BASE_URL, callback)

    response, error = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response.status_code == 200
    assert response.text == "allowed"
    assert error is None
    assert attempts["count"] == 2


@responses.activate
def test_returns_the_last_blocked_response_after_every_attempt(
    scraper_instance, monkeypatch
):
    delays = []
    monkeypatch.setattr(scraper.time, "sleep", delays.append)

    def callback(request):
        return (403, {"Server": "cloudflare"}, "blocked")

    responses.add_callback(responses.GET, BASE_URL, callback)

    response, error = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response is not None
    assert response.status_code == 403
    assert error is None
    assert len(responses.calls) == scraper.LOGIN_ATTEMPTS
    assert delays == [
        scraper.LOGIN_BACKOFF_SECONDS,
        scraper.LOGIN_BACKOFF_SECONDS * 2,
    ]


@responses.activate
def test_returns_none_when_every_attempt_raises(scraper_instance):
    def callback(request):
        raise requests.ConnectionError("connection reset")

    responses.add_callback(responses.GET, BASE_URL, callback)

    response, error = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response is None
    assert isinstance(error, requests.ConnectionError)
    assert len(responses.calls) == scraper.LOGIN_ATTEMPTS


def test_applies_the_default_timeout(scraper_instance, response_factory):
    session = RecordingSession(response_factory(status=200, body="ok"))
    scraper_instance.session = session

    scraper_instance._request_with_retry("GET", BASE_URL)

    method, url, kwargs = session.calls[0]
    assert method == "GET"
    assert url == BASE_URL
    assert kwargs["timeout"] == scraper.REQUEST_TIMEOUT


def test_keeps_an_explicit_timeout(scraper_instance, response_factory):
    session = RecordingSession(response_factory(status=200, body="ok"))
    scraper_instance.session = session

    scraper_instance._request_with_retry("GET", BASE_URL, timeout=7)

    assert session.calls[0][2]["timeout"] == 7


def test_uses_post_for_post_requests(scraper_instance, response_factory):
    session = RecordingSession(response_factory(status=200, body="ok"))
    scraper_instance.session = session

    scraper_instance._request_with_retry("POST", BASE_URL, data={"name": "12345678"})

    method, _, kwargs = session.calls[0]
    assert method == "POST"
    assert kwargs["data"] == {"name": "12345678"}


def record_delays(monkeypatch):
    delays = []
    monkeypatch.setattr(scraper.time, "sleep", delays.append)
    return delays


@pytest.mark.parametrize("status", [403, 500, 502, 503])
@responses.activate
def test_retries_403_and_server_errors_up_to_the_cap(
    scraper_instance, monkeypatch, status
):
    delays = record_delays(monkeypatch)
    responses.add(responses.GET, BASE_URL, status=status)

    response, _ = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response.status_code == status
    assert len(responses.calls) == scraper.LOGIN_ATTEMPTS
    assert len(delays) == scraper.LOGIN_ATTEMPTS - 1


@responses.activate
def test_backoff_doubles_and_is_capped(scraper_instance, monkeypatch):
    delays = record_delays(monkeypatch)
    monkeypatch.setattr(scraper, "LOGIN_ATTEMPTS", 6)
    responses.add(responses.GET, BASE_URL, status=403)

    scraper_instance._request_with_retry("GET", BASE_URL)

    assert delays == [5, 10, 20, 30, 30]


@pytest.mark.parametrize("status", [200, 404])
@responses.activate
def test_does_not_retry_other_responses_served_by_cloudflare(scraper_instance, status):
    responses.add(
        responses.GET, BASE_URL, status=status, headers={"Server": "cloudflare"}
    )

    response, _ = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response.status_code == status
    assert len(responses.calls) == 1


def test_retries_a_cloudscraper_challenge_error(scraper_instance, response_factory):
    ok = response_factory(status=200, body="ok")

    class ChallengedSession(RecordingSession):
        def get(self, url, **kwargs):
            result = super().get(url, **kwargs)
            if len(self.calls) == 1:
                raise CloudflareChallengeError("challenge")
            return result

    session = ChallengedSession(ok)
    scraper_instance.session = session

    response, error = scraper_instance._request_with_retry("GET", BASE_URL)

    assert response is ok
    assert error is None
    assert len(session.calls) == 2


def test_cancel_interrupts_a_backoff_wait(
    scraper_instance, response_factory, monkeypatch
):
    monkeypatch.setattr(scraper.time, "sleep", REAL_SLEEP)
    monkeypatch.setattr(scraper, "LOGIN_BACKOFF_SECONDS", 10)
    session = RecordingSession(response_factory(status=403))
    scraper_instance.session = session
    timer = threading.Timer(0.1, scraper_instance.cancel)
    timer.start()
    started = time.monotonic()

    result = scraper_instance._request_with_retry("GET", BASE_URL)

    timer.join()
    assert result == (None, None)
    assert time.monotonic() - started < 5
    assert len(session.calls) == 1
