"""QtWebEngine-backed page fetcher.

The Maynooth site sits behind Cloudflare bot protection. A plain HTTP client
(``requests``/``cloudscraper``) is blocked by its TLS fingerprint. A real
Chromium engine is not. This module drives a hidden ``QWebEngineView`` on the
main thread and exposes a blocking API that worker threads can call.

The view stays hidden by default. Pass ``visible=True`` to show it when a
challenge needs a human.
"""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, QUrlQuery, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

logger = logging.getLogger(__name__)

# A page load can take a while on a slow connection. The worker waits this long
# before giving up and reporting a timeout.
LOAD_TIMEOUT_SECONDS = 60
# Cloudflare's interstitial sometimes needs a moment after loadFinished.
SETTLE_SECONDS = 2.0
COOKIE_WAIT_MS = 400


class BrowserError(Exception):
    """Raised when a page load or login fails in the browser."""


@dataclass
class PageResponse:
    """Minimal stand-in for a requests response."""

    status_code: int
    text: str
    url: str
    headers: dict = field(default_factory=dict)
    content: bytes = b""


class BrowserSession(QObject):
    """A hidden Chromium session that fetches pages for worker threads.

    All Qt work happens on the thread that creates this object (the main
    thread). Worker threads call :meth:`get` and :meth:`login`; those block
    until the main thread has loaded the page.
    """

    _wake = Signal()

    def __init__(
        self, storage_path: str | None = None, visible: bool = False, parent=None
    ):
        super().__init__(parent)
        self._visible = visible
        self._queue: queue.Queue = queue.Queue()
        self._pending = None
        self._closed = False
        self._login_credentials = None
        self._login_submitted = False

        if storage_path:
            profile = QWebEngineProfile("maynooth", self)
            profile.setPersistentStoragePath(storage_path)
            profile.setCachePath(storage_path)
            profile.setPersistentCookiesPolicy(
                QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
            )
        else:
            profile = QWebEngineProfile.defaultProfile()

        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(profile, self.view))
        if not visible:
            self.view.hide()
        self.view.loadFinished.connect(self._on_load_finished)
        self.view.page().profile().downloadRequested.connect(
            self._on_download_requested
        )
        self._wake.connect(self._drain, Qt.ConnectionType.QueuedConnection)
        self._download_state = None

    # -- worker-thread API --------------------------------------------------

    def get(
        self,
        url: str,
        params: dict | None = None,
        timeout: float = LOAD_TIMEOUT_SECONDS,
    ):
        """Load ``url`` and return a :class:`PageResponse`."""
        return self._submit(("get", url, params, timeout))

    def login(
        self,
        url: str,
        username: str,
        password: str,
        timeout: float = LOAD_TIMEOUT_SECONDS,
    ):
        """Fill and submit the Drupal login form at ``url``.

        Returns ``None`` on success or an error string.
        """
        return self._submit(("login", url, (username, password), timeout))

    def cookies(self, timeout: float = 10.0) -> dict:
        """Return the current session cookies as a plain dict."""
        return self._submit(("cookies", None, None, timeout))

    def download(self, url: str, dest_path: str, timeout: float = 60.0) -> bool:
        """Download a file using the browser's session cookies.

        Runs on the calling thread. Falls back to a browser download when the
        plain request is refused.
        """
        import requests

        try:
            jar = self.cookies()
            response = requests.get(url, cookies=jar, timeout=timeout)
        except Exception as exc:
            logger.error(f"Download request failed for {url}: {exc}")
            return False
        if response.status_code == 200 and response.content:
            with open(dest_path, "wb") as handle:
                handle.write(response.content)
            return True
        logger.warning(
            f"Download refused ({response.status_code}) for {url}; "
            "falling back to browser download"
        )
        return self._browser_download(url, dest_path, timeout)

    def _browser_download(self, url: str, dest_path: str, timeout: float) -> bool:
        """Download through the browser's download engine."""
        return self._submit(("download", (url, dest_path), None, timeout))

    def close(self):
        self._closed = True
        self.view.deleteLater()

    # -- internals ----------------------------------------------------------

    def _submit(self, request):
        timeout = request[3]
        event = threading.Event()
        holder = {}
        self._queue.put((request, event, holder))
        self._wake.emit()
        if not event.wait(timeout):
            raise TimeoutError(f"browser request timed out: {request[0]}")
        if "error" in holder:
            raise BrowserError(holder["error"])
        return holder.get("value")

    def _drain(self):
        """Main thread: start the next queued request."""
        if self._pending is not None or self._closed:
            return
        try:
            request, event, holder = self._queue.get_nowait()
        except queue.Empty:
            return
        self._pending = (request, event, holder)
        kind = request[0]
        if kind == "cookies":
            self._finish_cookies()
        elif kind == "login":
            self._login_credentials = request[2]
            self._login_submitted = False
            self.view.load(QUrl(request[1]))
        elif kind == "download":
            url, dest_path = request[1]
            self._download_dest = dest_path
            self.view.load(QUrl(url))
        else:
            url, params = request[1], request[2]
            qurl = QUrl(url)
            if params:
                query = QUrlQuery()
                for key, value in params.items():
                    query.addQueryItem(str(key), str(value))
                qurl.setQuery(query)
            self.view.load(qurl)

    def _finish(self, value):
        if self._pending is None:
            return
        _request, event, holder = self._pending
        self._pending = None
        holder["value"] = value
        event.set()
        self._wake.emit()

    def _fail(self, error):
        if self._pending is None:
            return
        _request, event, holder = self._pending
        self._pending = None
        holder["error"] = error
        event.set()
        self._wake.emit()

    def _on_load_finished(self, ok):
        if self._pending is None:
            return
        request, _event, _holder = self._pending
        kind = request[0]
        if kind == "download":
            # A download either starts (downloadRequested) or the page loads
            # and we treat it as a failed download.
            self._finish(False)
            return
        if kind == "login" and not self._login_submitted:
            self._submit_login_form()
            return
        self.view.page().toHtml(lambda html: self._finish_html(html, ok))

    def _submit_login_form(self):
        username, password = self._login_credentials
        js = (
            "(() => {\n"
            "  const name = document.querySelector('#edit-name');\n"
            "  const pass = document.querySelector('#edit-pass');\n"
            "  if (!name || !pass) return false;\n"
            "  name.value = " + _js_str(username) + ";\n"
            "  pass.value = " + _js_str(password) + ";\n"
            "  const form = document.querySelector('#user-login')"
            " || document.querySelector('form[id*=login]');\n"
            "  if (form) { form.submit(); return true; }\n"
            "  return false;\n"
            "})()\n"
        )
        self._login_submitted = True
        self.view.page().runJavaScript(js)

    def _finish_html(self, html, ok):
        if self._pending is None:
            return
        request, _event, _holder = self._pending
        kind = request[0]
        text = html or ""
        if kind == "login":
            self._login_submitted = False
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(text, "html.parser")
            if (
                soup.find(id="user-login") is not None
                or soup.find(id="user-login-form") is not None
            ):
                self._fail("Login failed: still on the login form")
                return
            error = soup.find(class_="messages--error") or soup.find(class_="error")
            if error is not None:
                self._fail(f"Login failed: {error.get_text(strip=True)}")
                return
            self._finish(None)
            return
        status = 200 if text.strip() else 0
        self._finish(PageResponse(status, text, self.view.url().toString()))

    def _finish_cookies(self):
        store = self.view.page().profile().cookieStore()
        result = {}

        def added(cookie):
            result[cookie.name()] = cookie.value()

        store.cookieAdded.connect(added)
        store.loadAllCookies()

        def done():
            try:
                store.cookieAdded.disconnect(added)
            except (RuntimeError, TypeError):
                pass
            self._finish(dict(result))

        QTimer.singleShot(COOKIE_WAIT_MS, done)

    def _on_download_requested(self, item):
        if self._pending is None or self._pending[0][0] != "download":
            item.cancel()
            return
        import os

        dest = self._pending[0][1][1]
        item.setDownloadDirectory(os.path.dirname(dest))
        item.setDownloadFileName(os.path.basename(dest))
        item.finished.connect(self._on_download_finished)
        item.accept()

    def _on_download_finished(self):
        if self._pending is None:
            return
        request = self._pending[0]
        if request[0] != "download":
            return
        import os

        dest = request[1][1]
        self._finish(os.path.isfile(dest) and os.path.getsize(dest) > 0)


def _js_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
