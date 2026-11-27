"""End-to-end tests for Scraper.start and Scraper.download_paper."""

import os
import threading
from urllib.parse import urljoin

import requests
import responses

import scraper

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


def many_papers_page(count):
    """Return a results page linking to `count` distinct 2024 papers."""
    links = "".join(
        f'<a href="{PAPERS}2024%20CS101%20Paper%20{n}.pdf">{n}</a>'
        for n in range(count)
    )
    return f"<html><body>{links}</body></html>"


def mock_results(login_body, results_body):
    responses.add_callback(
        responses.GET, BASE_URL, login_or_results(login_body, results_body)
    )


def login_posts():
    return [call for call in responses.calls if call.request.method == "POST"]


def start(instance, tmp_path, module="CS101", password="hunter2"):
    return instance.start("12345678", password, module, str(tmp_path))


# ---------------------------------------------------------------- one session
@responses.activate
def test_start_logs_in_only_once_for_several_modules(
    scraper_instance, fixture_html, tmp_path
):
    def callback(request):
        if "code_value_1" in request.url:
            return (200, {}, "<html><body>No results.</body></html>")
        return (200, {}, fixture_html("login_page.html"))

    responses.add_callback(responses.GET, BASE_URL, callback)
    responses.add(responses.POST, BASE_URL, body=fixture_html("login_success.html"))

    for module in ("CS101", "CS102", "CS103"):
        start(scraper_instance, tmp_path, module)

    assert len(login_posts()) == 1
    # One login page, one login POST, then one query per module.
    assert len(responses.calls) == 5


@responses.activate
def test_start_logs_in_again_when_the_session_has_expired(
    scraper_instance, fixture_html, tmp_path
):
    scraper_instance.allowed_years = {"2024"}
    queries = []

    def callback(request):
        if "code_value_1" not in request.url:
            return (200, {}, fixture_html("login_page.html"))
        queries.append(request.url)
        # The second query finds the session gone and shows the login form.
        if len(queries) == 2:
            return (200, {}, fixture_html("login_page.html"))
        return (200, {}, fixture_html("results_page.html"))

    responses.add_callback(responses.GET, BASE_URL, callback)
    responses.add(responses.POST, BASE_URL, body=fixture_html("login_success.html"))
    responses.add(responses.GET, PDF_2024, body=b"%PDF-1.4 test")

    assert start(scraper_instance, tmp_path, "CS101") is True
    assert start(scraper_instance, tmp_path, "CS102") is True

    assert len(login_posts()) == 2
    assert len(queries) == 3


@responses.activate
def test_start_does_not_resubmit_rejected_credentials(
    scraper_instance, fixture_html, tmp_path
):
    responses.add(responses.GET, BASE_URL, body=fixture_html("login_page.html"))
    responses.add(responses.POST, BASE_URL, body=fixture_html("login_rejected.html"))

    first = start(scraper_instance, tmp_path, "CS101", "wrong")
    second = start(scraper_instance, tmp_path, "CS102", "wrong")

    assert first == second == "Error: Invalid credentials"
    assert len(login_posts()) == 1


@responses.activate
def test_start_retries_the_login_after_a_transient_failure(
    scraper_instance, fixture_html, tmp_path
):
    blocked = {"on": True}

    def callback(request):
        if blocked["on"]:
            return (403, {"Server": "cloudflare"}, "blocked")
        return (200, {}, fixture_html("login_success.html"))

    responses.add_callback(responses.GET, BASE_URL, callback)

    assert start(scraper_instance, tmp_path).startswith("Error: Blocked")
    blocked["on"] = False

    assert start(scraper_instance, tmp_path) == "No papers found for this module"


# ---------------------------------------------------------------- bounded pool
@responses.activate
def test_start_downloads_on_a_bounded_pool(
    scraper_instance, fixture_html, tmp_path, monkeypatch
):
    total = scraper.MAX_DOWNLOAD_WORKERS * 5
    scraper_instance.allowed_years = {"2024"}
    mock_results(fixture_html("login_success.html"), many_papers_page(total))
    # Passes only if the pool really runs MAX_DOWNLOAD_WORKERS tasks at once.
    barrier = threading.Barrier(scraper.MAX_DOWNLOAD_WORKERS, timeout=5)
    lock = threading.Lock()
    state = {"active": 0, "peak": 0, "threads": set()}

    def fake_download(url, output_folder, module_code, progress_update=None):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
            state["threads"].add(threading.get_ident())
        barrier.wait()
        with lock:
            state["active"] -= 1
        progress_update()
        return True

    monkeypatch.setattr(scraper_instance, "download_paper", fake_download)
    progress = []
    scraper_instance.progress_callback = lambda current, of: progress.append(
        (current, of)
    )

    assert start(scraper_instance, tmp_path) is True

    assert state["peak"] == scraper.MAX_DOWNLOAD_WORKERS
    assert len(state["threads"]) == scraper.MAX_DOWNLOAD_WORKERS
    assert progress == [(n, total) for n in range(1, total + 1)]


@responses.activate
def test_progress_restarts_for_each_module(scraper_instance, fixture_html, tmp_path):
    scraper_instance.allowed_years = {"2024"}
    mock_results(fixture_html("login_success.html"), fixture_html("results_page.html"))
    responses.add(responses.GET, PDF_2024, body=b"%PDF-1.4 test")
    progress = []
    scraper_instance.progress_callback = lambda current, total: progress.append(
        (current, total)
    )

    start(scraper_instance, tmp_path, "CS101")
    start(scraper_instance, tmp_path, "CS102")

    assert progress == [(1, 1), (1, 1)]


@responses.activate
def test_start_reports_failed_downloads_from_the_pool(
    scraper_instance, fixture_html, tmp_path
):
    scraper_instance.allowed_years = {"2024"}
    mock_results(fixture_html("login_success.html"), fixture_html("results_page.html"))
    responses.add(responses.GET, PDF_2024, status=404)

    result = start(scraper_instance, tmp_path)

    assert result == ("Error: 0 of 1 downloaded, 1 failed: 2024-CS101-January.pdf")


# ---------------------------------------------------------------- cancel
@responses.activate
def test_start_after_cancel_makes_no_requests(scraper_instance, tmp_path):
    scraper_instance.cancel()

    assert start(scraper_instance, tmp_path) == scraper.CANCELLED_RESULT
    assert len(responses.calls) == 0


@responses.activate
def test_cancel_during_login_stops_before_the_module_query(
    scraper_instance, fixture_html, tmp_path
):
    def callback(request):
        scraper_instance.cancel()
        return (200, {}, fixture_html("login_page.html"))

    responses.add_callback(responses.GET, BASE_URL, callback)

    assert start(scraper_instance, tmp_path) == scraper.CANCELLED_RESULT
    assert len(responses.calls) == 1


@responses.activate
def test_cancel_during_downloads_skips_the_remaining_papers(
    scraper_instance, fixture_html, tmp_path
):
    total = scraper.MAX_DOWNLOAD_WORKERS * 5
    scraper_instance.allowed_years = {"2024"}
    mock_results(fixture_html("login_success.html"), many_papers_page(total))

    def cancel_on_download(request):
        scraper_instance.cancel()
        return (200, {}, b"%PDF-1.4 late")

    for n in range(total):
        responses.add_callback(
            responses.GET,
            f"{PAPERS}2024%20CS101%20Paper%20{n}.pdf",
            cancel_on_download,
        )

    result = start(scraper_instance, tmp_path)

    assert result == scraper.CANCELLED_RESULT
    assert 1 <= len(pdf_urls()) <= scraper.MAX_DOWNLOAD_WORKERS
    # Responses that arrive after the cancel are dropped.
    assert os.listdir(tmp_path / "CS101" / "papers") == []


@responses.activate
def test_download_paper_returns_none_once_cancelled(scraper_instance, tmp_path):
    scraper_instance.cancel()
    progress = []

    result = scraper_instance.download_paper(
        PDF_2023, str(tmp_path), "CS101", lambda: progress.append(1)
    )

    assert result is None
    assert progress == []
    assert len(responses.calls) == 0


@responses.activate
def test_download_paper_retries_a_transient_403(scraper_instance, tmp_path):
    papers_dir = tmp_path / "CS101" / "papers"
    papers_dir.mkdir(parents=True)
    responses.add(responses.GET, PDF_2023, status=403)
    responses.add(responses.GET, PDF_2023, body=b"%PDF-1.4 second try")
    progress = []

    result = scraper_instance.download_paper(
        PDF_2023, str(tmp_path), "CS101", lambda: progress.append(1)
    )

    assert result is True
    assert (papers_dir / "2023-CS101-January.pdf").read_bytes() == (
        b"%PDF-1.4 second try"
    )
    assert len(responses.calls) == 2
    assert progress == [1]
