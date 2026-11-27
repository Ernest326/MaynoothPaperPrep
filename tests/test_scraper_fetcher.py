"""Tests for the optional browser fetcher path in Scraper."""

from types import SimpleNamespace

from maynoothprep import scraper as scraper_module


class FakeFetcher:
    """Minimal stand-in for ui.browser.BrowserSession."""

    def __init__(self, login_error=None, page_html="<html></html>", download_ok=True):
        self.login_error = login_error
        self.page_html = page_html
        self.download_ok = download_ok
        self.calls = []

    def login(self, url, username, password):
        self.calls.append(("login", url, (username, password)))
        if self.login_error:
            raise RuntimeError(self.login_error)

    def get(self, url, params=None):
        self.calls.append(("get", url, params))
        return SimpleNamespace(status_code=200, text=self.page_html, headers={})

    def download(self, url, dest):
        self.calls.append(("download", url, dest))
        return self.download_ok


def test_login_uses_the_fetcher():
    fetcher = FakeFetcher()
    scraper = scraper_module.Scraper(fetcher=fetcher)
    assert scraper._login("12345678", "secret") is None
    assert fetcher.calls[0][0] == "login"


def test_login_reports_fetcher_error():
    fetcher = FakeFetcher(login_error="bad credentials")
    scraper = scraper_module.Scraper(fetcher=fetcher)
    result = scraper._login("12345678", "secret")
    assert result == scraper_module.INVALID_CREDENTIALS_ERROR


def test_fetch_results_uses_the_fetcher():
    fetcher = FakeFetcher(page_html="<html>results</html>")
    scraper = scraper_module.Scraper(fetcher=fetcher)
    response, error = scraper._fetch_results("CS401")
    assert error is None
    assert response.text == "<html>results</html>"
    assert fetcher.calls[0][0] == "get"


def test_download_uses_the_fetcher(tmp_path):
    fetcher = FakeFetcher(download_ok=True)
    scraper = scraper_module.Scraper(fetcher=fetcher)
    result = scraper.download_paper(
        "https://example.test/paper.pdf", str(tmp_path), "CS401"
    )
    assert result is True
    assert fetcher.calls[0][0] == "download"
