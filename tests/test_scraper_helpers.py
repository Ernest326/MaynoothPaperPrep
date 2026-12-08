"""Unit tests for the pure helper functions in scraper.py."""

import datetime

import pytest

import scraper

PAPERS = "https://www.maynoothuniversity.ie/sites/default/files/exam-papers/"


def test_default_allowed_years_is_a_six_year_window():
    years = scraper.default_allowed_years()
    current_year = datetime.date.today().year
    assert years == [str(year) for year in range(current_year - 5, current_year + 1)]
    assert len(years) == 6
    assert years == sorted(years)


def test_default_allowed_years_constant_matches_the_function():
    assert scraper.DEFAULT_ALLOWED_YEARS == scraper.default_allowed_years()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (PAPERS + "2020%20CS424%20January.pdf", "2020-CS424-January.pdf"),
        (PAPERS + "2021%20CS101%20January.pdf?download=1", "2021-CS101-January.pdf"),
        (
            PAPERS + "2023%20MA201%20August%20Repeat.pdf#page=2",
            "2023-MA201-August-Repeat.pdf",
        ),
        (PAPERS + "2024%20CS101%20%E2%80%93%20Paper.pdf", "2024-CS101-Paper.pdf"),
        ("https://www.maynoothuniversity.ie/../../etc/passwd", "passwd.pdf"),
        (PAPERS + "2022%2FCS101.pdf", "2022-CS101.pdf"),
        (PAPERS + "2024%20CS101%20%2E%2E%2Fsecret.pdf", "2024-CS101-secret.pdf"),
        (PAPERS, "paper.pdf"),
        (PAPERS + "...", "paper.pdf"),
        (PAPERS + "paper", "paper.pdf"),
        (PAPERS + "2024%09CS101.pdf", "2024CS101.pdf"),
    ],
)
def test_clean_filename(url, expected):
    assert scraper._clean_filename(url) == expected


def test_clean_filename_strips_control_characters():
    assert scraper._clean_filename(PAPERS + "2024%00CS101.pdf") == "2024CS101.pdf"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CS101", "CS101"),
        (" CS101 ", "CS101"),
        ("MA201", "MA201"),
        ("PH301A", "PH301A"),
        ("CS 101", "CS 101"),
        ("CS-101", "CS-101"),
        ("CS101.", "CS101"),
        ("CS101\x00", "CS101"),
    ],
)
def test_safe_module_code_keeps_valid_codes(raw, expected):
    assert scraper._safe_module_code(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", ".", "..", "../etc", "..\\etc", "CS/101", "CS\\101", "~root"],
)
def test_safe_module_code_rejects_path_like_codes(raw):
    assert scraper._safe_module_code(raw) == ""


def test_safe_module_code_rejects_none():
    assert scraper._safe_module_code(None) == ""


def test_looks_blocked_handles_missing_response():
    assert scraper._looks_blocked(None) is False


def test_looks_blocked_detects_403(response_factory):
    assert scraper._looks_blocked(response_factory(status=403)) is True


def test_looks_blocked_detects_cf_mitigated_header(response_factory):
    response = response_factory(status=200, headers={"cf-mitigated": "challenge"})
    assert scraper._looks_blocked(response) is True


def test_looks_blocked_detects_cloudflare_server_header(response_factory):
    response = response_factory(status=200, headers={"Server": "Cloudflare"})
    assert scraper._looks_blocked(response) is True


def test_looks_blocked_detects_attention_required_body(response_factory):
    response = response_factory(status=200, body="<title>Attention Required!</title>")
    assert scraper._looks_blocked(response) is True


def test_looks_blocked_allows_a_normal_response(response_factory):
    response = response_factory(
        status=200, body="<html><body>Exam papers</body></html>"
    )
    assert scraper._looks_blocked(response) is False


def test_login_form_present_on_the_login_page(fixture_html):
    assert scraper._login_form_present(fixture_html("login_page.html")) is True


def test_login_form_present_on_a_rejected_login(fixture_html):
    assert scraper._login_form_present(fixture_html("login_rejected.html")) is True


def test_login_form_absent_after_a_successful_login(fixture_html):
    # The page still carries a form_build_id on the search form, so this also
    # covers the "logout link means authenticated" branch.
    assert scraper._login_form_present(fixture_html("login_success.html")) is False


def test_login_form_present_detects_named_fields_only():
    body = '<form><input name="name"><input name="pass"></form>'
    assert scraper._login_form_present(body) is True


def test_login_form_present_detects_form_id_value():
    body = '<form><input name="form_id" value="user_login"></form>'
    assert scraper._login_form_present(body) is True


def test_login_form_absent_on_empty_page():
    assert scraper._login_form_present("") is False
    assert scraper._login_form_present(None) is False
