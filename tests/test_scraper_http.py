"""Tests for Scraper._request_with_retry."""

import requests
import responses

import scraper

BASE_URL = "https://www.maynoothuniversity.ie/library/exam-papers"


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
