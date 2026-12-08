"""Tests for Scraper._login and its Drupal login detection."""

from urllib.parse import parse_qs

import requests
import responses

import scraper

LOGIN_URL = "https://www.maynoothuniversity.ie/library/exam-papers"
FORM_BUILD_ID = "form-8f3c2a1b9d4e5f60718293a4b5c6d7e8"


@responses.activate
def test_login_posts_the_form_build_id_and_returns_none(scraper_instance, fixture_html):
    responses.add(responses.GET, LOGIN_URL, body=fixture_html("login_page.html"))
    responses.add(responses.POST, LOGIN_URL, body=fixture_html("login_success.html"))

    result = scraper_instance._login("12345678", "hunter2")

    assert result is None
    assert [call.request.method for call in responses.calls] == ["GET", "POST"]
    payload = parse_qs(responses.calls[1].request.body)
    assert payload["name"] == ["12345678"]
    assert payload["pass"] == ["hunter2"]
    assert payload["form_id"] == ["user_login"]
    assert payload["form_build_id"] == [FORM_BUILD_ID]


@responses.activate
def test_login_reports_invalid_credentials_when_the_form_returns(
    scraper_instance, fixture_html
):
    responses.add(responses.GET, LOGIN_URL, body=fixture_html("login_page.html"))
    responses.add(responses.POST, LOGIN_URL, body=fixture_html("login_rejected.html"))

    result = scraper_instance._login("12345678", "wrong-password")

    assert result == "Error: Invalid credentials"


@responses.activate
def test_login_reports_invalid_credentials_from_an_error_marker(scraper_instance):
    # Drupal can answer without the form but with an error message.
    body = "<html><body><p>Too many failed login attempts.</p></body></html>"
    responses.add(responses.GET, LOGIN_URL, body=body)
    responses.add(responses.POST, LOGIN_URL, body=body)

    result = scraper_instance._login("12345678", "wrong-password")

    assert result == "Error: Invalid credentials"


@responses.activate
def test_login_succeeds_without_posting_when_no_form_is_present(
    scraper_instance, fixture_html
):
    responses.add(responses.GET, LOGIN_URL, body=fixture_html("login_success.html"))

    result = scraper_instance._login("12345678", "hunter2")

    assert result is None
    assert len(responses.calls) == 1
    assert responses.calls[0].request.method == "GET"


@responses.activate
def test_login_reports_a_blocked_login_page(scraper_instance):
    def callback(request):
        return (403, {"Server": "cloudflare"}, "blocked")

    responses.add_callback(responses.GET, LOGIN_URL, callback)

    result = scraper_instance._login("12345678", "hunter2")

    assert result == "Error: Blocked by Cloudflare/WAF while fetching login page"
    assert len(responses.calls) == scraper.LOGIN_ATTEMPTS


@responses.activate
def test_login_reports_a_blocked_login_post(scraper_instance, fixture_html):
    responses.add(responses.GET, LOGIN_URL, body=fixture_html("login_page.html"))

    def callback(request):
        return (403, {"cf-mitigated": "challenge"}, "blocked")

    responses.add_callback(responses.POST, LOGIN_URL, callback)

    result = scraper_instance._login("12345678", "hunter2")

    assert result == "Error: Blocked by Cloudflare/WAF during login"


@responses.activate
def test_login_reports_an_unexpected_login_page_status(scraper_instance):
    responses.add(responses.GET, LOGIN_URL, status=404, body="not found")

    result = scraper_instance._login("12345678", "hunter2")

    assert result == "Error: Unable to load login page (HTTP 404)"


@responses.activate
def test_login_reports_a_network_error_fetching_the_login_page(scraper_instance):
    def callback(request):
        raise requests.ConnectionError("connection reset")

    responses.add_callback(responses.GET, LOGIN_URL, callback)

    result = scraper_instance._login("12345678", "hunter2")

    assert result.startswith("Error: Network error fetching login page")


@responses.activate
def test_login_reports_a_network_error_during_the_post(scraper_instance, fixture_html):
    responses.add(responses.GET, LOGIN_URL, body=fixture_html("login_page.html"))

    def callback(request):
        raise requests.ConnectionError("connection reset")

    responses.add_callback(responses.POST, LOGIN_URL, callback)

    result = scraper_instance._login("12345678", "hunter2")

    assert result.startswith("Error: Network error during login")
