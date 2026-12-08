"""End-to-end tests for Scraper.start and Scraper.download_paper."""

import os
from urllib.parse import urljoin

import requests
import responses

BASE_URL = "https://www.maynoothuniversity.ie/library/exam-papers"
PAPERS = "https://www.maynoothuniversity.ie/sites/default/files/exam-papers/"
PDF_2024 = PAPERS + "2024%20CS101%20January.pdf"
PDF_2023 = PAPERS + "2023%20CS101%20January.pdf"
PDF_2019 = PAPERS + "2019%20CS101%20January.pdf"


def login_or_results(login_body, results_body):
    """Answer the login GET and the module query from one callback."""

    def callback(request):
        if "code_value_1" in request.url:
            return (200, {}, results_body)
        return (200, {}, login_body)

    return callback


def pdf_urls():
    """Return the URLs of every PDF link requested during a test."""
    return [
        call.request.url
        for call in responses.calls
        if call.request.url.endswith(".pdf")
    ]


@responses.activate
def test_start_downloads_only_papers_in_the_allowed_years(
    scraper_instance, fixture_html, tmp_path
):
    scraper_instance.allowed_years = {"2024"}
    responses.add_callback(
        responses.GET,
        BASE_URL,
        login_or_results(
            fixture_html("login_success.html"),
            fixture_html("results_page.html"),
        ),
    )
    responses.add(
        responses.GET, PDF_2024, body=b"%PDF-1.4 test", content_type="application/pdf"
    )

    result = scraper_instance.start("12345678", "hunter2", "CS101", str(tmp_path))

    assert result is True
    papers_dir = tmp_path / "CS101" / "papers"
    assert (papers_dir / "2024-CS101-January.pdf").read_bytes() == b"%PDF-1.4 test"
    assert not (papers_dir / "2023-CS101-January.pdf").exists()
    assert not (papers_dir / "2019-CS101-January.pdf").exists()
    # The duplicate 2024 link is de-duplicated before downloading.
    assert pdf_urls() == [PDF_2024]


@responses.activate
def test_start_resolves_relative_pdf_links(scraper_instance, fixture_html, tmp_path):
    scraper_instance.allowed_years = {"2022"}
    responses.add_callback(
        responses.GET,
        BASE_URL,
        login_or_results(
            fixture_html("login_success.html"),
            fixture_html("results_page.html"),
        ),
    )
    resolved = urljoin(
        BASE_URL, "sites/default/files/exam-papers/2022%20CS101%20January.pdf"
    )
    responses.add(responses.GET, resolved, body=b"%PDF-1.4 relative")

    result = scraper_instance.start("12345678", "hunter2", "CS101", str(tmp_path))

    assert result is True
    assert pdf_urls() == [resolved]
    assert (tmp_path / "CS101" / "papers" / "2022-CS101-January.pdf").is_file()


@responses.activate
def test_start_reports_when_a_year_filter_matches_nothing(
    scraper_instance, fixture_html, tmp_path
):
    scraper_instance.allowed_years = {"1999"}
    responses.add_callback(
        responses.GET,
        BASE_URL,
        login_or_results(
            fixture_html("login_success.html"),
            fixture_html("results_page.html"),
        ),
    )

    result = scraper_instance.start("12345678", "hunter2", "CS101", str(tmp_path))

    assert result == "No papers found for this module in years 1999-1999"
    assert pdf_urls() == []


@responses.activate
def test_start_reports_when_the_page_has_no_pdf_links(
    scraper_instance, fixture_html, tmp_path
):
    responses.add_callback(
        responses.GET,
        BASE_URL,
        login_or_results(
            fixture_html("login_success.html"),
            "<html><body><p>No results found.</p></body></html>",
        ),
    )

    result = scraper_instance.start("12345678", "hunter2", "CS101", str(tmp_path))

    assert result == "No papers found for this module"


@responses.activate
def test_start_rejects_a_path_like_module_code(
    scraper_instance, fixture_html, tmp_path
):
    responses.add_callback(
        responses.GET,
        BASE_URL,
        login_or_results(
            fixture_html("login_success.html"),
            fixture_html("results_page.html"),
        ),
    )

    result = scraper_instance.start("12345678", "hunter2", "../evil", str(tmp_path))

    assert result == "Error: Invalid module code"
    assert os.listdir(tmp_path) == []
    assert pdf_urls() == []


@responses.activate
def test_start_reports_a_blocked_results_page(scraper_instance, fixture_html, tmp_path):
    def callback(request):
        if "code_value_1" in request.url:
            return (403, {"Server": "cloudflare"}, "blocked")
        return (200, {}, fixture_html("login_success.html"))

    responses.add_callback(responses.GET, BASE_URL, callback)

    result = scraper_instance.start("12345678", "hunter2", "CS101", str(tmp_path))

    assert result == "Error: Blocked by Cloudflare/WAF while fetching exam papers"


@responses.activate
def test_start_aborts_when_the_login_is_rejected(
    scraper_instance, fixture_html, tmp_path
):
    responses.add(responses.GET, BASE_URL, body=fixture_html("login_page.html"))
    responses.add(responses.POST, BASE_URL, body=fixture_html("login_rejected.html"))

    result = scraper_instance.start(
        "12345678", "wrong-password", "CS101", str(tmp_path)
    )

    assert result == "Error: Invalid credentials"
    assert all("code_value_1" not in call.request.url for call in responses.calls)


@responses.activate
def test_start_calls_the_progress_callback(scraper_instance, fixture_html, tmp_path):
    scraper_instance.allowed_years = {"2024"}
    responses.add_callback(
        responses.GET,
        BASE_URL,
        login_or_results(
            fixture_html("login_success.html"),
            fixture_html("results_page.html"),
        ),
    )
    responses.add(responses.GET, PDF_2024, body=b"%PDF-1.4 test")
    progress = []
    scraper_instance.progress_callback = lambda current, total: progress.append(
        (current, total)
    )

    assert scraper_instance.start("12345678", "hunter2", "CS101", str(tmp_path)) is True
    assert progress == [(1, 1)]


@responses.activate
def test_download_paper_writes_the_file_and_reports_progress(
    scraper_instance, tmp_path
):
    papers_dir = tmp_path / "CS101" / "papers"
    papers_dir.mkdir(parents=True)
    responses.add(responses.GET, PDF_2023, body=b"%PDF-1.4 payload")
    progress = []

    result = scraper_instance.download_paper(
        PDF_2023, str(tmp_path), "CS101", lambda: progress.append(1)
    )

    assert result is True
    assert (papers_dir / "2023-CS101-January.pdf").read_bytes() == b"%PDF-1.4 payload"
    assert progress == [1]


@responses.activate
def test_download_paper_skips_an_existing_file_without_a_request(
    scraper_instance, tmp_path
):
    papers_dir = tmp_path / "CS101" / "papers"
    papers_dir.mkdir(parents=True)
    existing = papers_dir / "2023-CS101-January.pdf"
    existing.write_bytes(b"already here")

    result = scraper_instance.download_paper(PDF_2023, str(tmp_path), "CS101")

    assert result is True
    assert existing.read_bytes() == b"already here"
    assert len(responses.calls) == 0


@responses.activate
def test_download_paper_returns_false_on_an_http_error(scraper_instance, tmp_path):
    papers_dir = tmp_path / "CS101" / "papers"
    papers_dir.mkdir(parents=True)
    responses.add(responses.GET, PDF_2019, status=404)

    result = scraper_instance.download_paper(PDF_2019, str(tmp_path), "CS101")

    assert result is False
    assert not (papers_dir / "2019-CS101-January.pdf").exists()


@responses.activate
def test_download_paper_returns_false_on_a_network_error(scraper_instance, tmp_path):
    papers_dir = tmp_path / "CS101" / "papers"
    papers_dir.mkdir(parents=True)

    def callback(request):
        raise requests.ConnectionError("connection reset")

    responses.add_callback(responses.GET, PDF_2019, callback)

    result = scraper_instance.download_paper(PDF_2019, str(tmp_path), "CS101")

    assert result is False
