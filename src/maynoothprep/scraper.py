import datetime
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urljoin

import cloudscraper
import requests
from bs4 import BeautifulSoup
from cloudscraper.exceptions import CaptchaException, CloudflareException

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_ALLOWED_YEARS",
    "LOGIN_ATTEMPTS",
    "LOGIN_BACKOFF_SECONDS",
    "LOGIN_ERROR_MARKERS",
    "REQUEST_TIMEOUT",
    "Scraper",
    "_clean_filename",
    "_login_form_present",
    "_looks_blocked",
    "_safe_module_code",
    "default_allowed_years",
]

# Timeout applied to every HTTP request (seconds).
REQUEST_TIMEOUT = 30
# Every request is retried a few times: the site intermittently answers with a
# Cloudflare 403 that clears after a short wait. The delay doubles after each
# attempt, starting at LOGIN_BACKOFF_SECONDS and capped at MAX_BACKOFF_SECONDS.
LOGIN_ATTEMPTS = 3
LOGIN_BACKOFF_SECONDS = 5
MAX_BACKOFF_SECONDS = 30
# How often a backoff wait checks whether the run has been cancelled.
CANCEL_POLL_SECONDS = 0.05
# Upper bound on simultaneous PDF downloads.
MAX_DOWNLOAD_WORKERS = 4
# Returned by Scraper.start when the run is cancelled before it completes.
CANCELLED_RESULT = "Cancelled"
INVALID_CREDENTIALS_ERROR = "Error: Invalid credentials"
# Text Drupal prints when the credentials are rejected.
LOGIN_ERROR_MARKERS = (
    "unrecognized username or password",
    "too many failed login attempts",
    "invalid username or password",
)


def default_allowed_years():
    """Return the default exam-paper year window as a list of strings.

    Covers the current year and the previous five years, e.g. for 2026:
    ["2021", "2022", "2023", "2024", "2025", "2026"].
    """
    current_year = datetime.date.today().year
    return [str(year) for year in range(current_year - 5, current_year + 1)]


DEFAULT_ALLOWED_YEARS = default_allowed_years()


def _looks_blocked(response):
    """Return True when a response looks like a Cloudflare/WAF block."""
    if response is None:
        return False
    if response.status_code == 403:
        return True
    headers = getattr(response, "headers", None) or {}
    if headers.get("cf-mitigated"):
        return True
    if "cloudflare" in str(headers.get("Server", "")).lower():
        return True
    text = getattr(response, "text", "") or ""
    return "Attention Required" in text


def _is_retryable(response):
    """Return True for responses worth retrying: 403, 5xx or a CF challenge.

    Deliberately narrower than _looks_blocked, which also matches any response
    served by Cloudflare, including successful ones.
    """
    if response.status_code == 403 or response.status_code >= 500:
        return True
    return bool(response.headers.get("cf-mitigated"))


def _login_form_present(text):
    """Return True when the Drupal user_login form is still on the page.

    Drupal answers a rejected login with HTTP 200 and the login form again, so
    success has to be decided from the body rather than the status code. A
    logout link is treated as proof that the session is authenticated, because
    form_build_id also appears on other Drupal forms.
    """
    soup = BeautifulSoup(text or "", "html.parser")
    if soup.find("form", {"id": "user-login-form"}):
        return True
    if soup.find("input", {"name": "form_id", "value": "user_login"}):
        return True
    if soup.find("input", {"name": "pass"}) and soup.find("input", {"name": "name"}):
        return True
    if soup.find("input", {"name": "form_build_id"}):
        return not soup.find("a", href=re.compile(r"logout", re.IGNORECASE))
    return False


def _clean_filename(url):
    """Return a filesystem-safe filename derived from a paper URL.

    Decodes percent-escapes, collapses whitespace/URL artifacts and strips any
    path components, so a link such as ".../2020%20CS424%20January.pdf" saves
    as "2020-CS424-January.pdf".
    """
    name = unquote(url.split("/")[-1])
    name = name.split("?")[0].split("#")[0]
    # A percent-encoded separator or ".." must not survive into the path.
    name = name.replace("\\", "-").replace("/", "-")
    name = re.sub(r"\.{2,}", "-", name)
    name = re.sub(r"[\x00-\x1f]", "", name)
    name = re.sub(r"\s+", " ", name).strip()
    name = re.sub(r"[^\w\-. ]+", "", name)
    name = re.sub(r"\s+", "-", name)
    name = re.sub(r"-{2,}", "-", name).strip(" .-")
    if name in ("", ".", ".."):
        name = "paper"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def _safe_module_code(module_code):
    """Return the module code as a single safe path component.

    Rejects anything containing a directory separator, a traversal segment or
    an absolute-path marker, returning an empty string so the caller can abort
    instead of writing outside the output folder.
    """
    code = str(module_code or "").strip()
    if not code:
        return ""
    if "/" in code or "\\" in code or ".." in code or code.startswith("~"):
        return ""
    code = re.sub(r"[\x00-\x1f]", "", code)
    code = re.sub(r"[^\w.\- ]+", "", code).strip(" .-")
    if code in ("", ".", ".."):
        return ""
    return code


class Scraper:
    """A logged-in exam paper session, reusable across several modules.

    Call start() once per module on the same instance; it logs in on the first
    call only. start() calls must not overlap. Cancellation is permanent, so
    create a new instance for a new run.
    """

    def __init__(self, allowed_years=None, fetcher=None):
        logger.debug("Initializing Scraper instance")
        # Optional browser-backed fetcher. When given, page loads and login go
        # through it instead of cloudscraper (Cloudflare blocks the Python TLS
        # fingerprint). Downloads still use requests with the browser cookies.
        self.fetcher = fetcher
        self.session = cloudscraper.create_scraper(
            browser={"browser": "chrome", "platform": "windows", "desktop": True}
        )
        self.url = "https://www.maynoothuniversity.ie/library/exam-papers"
        logger.debug(f"Scraper initialized with URL: {self.url}")
        if allowed_years is None:
            self.allowed_years = set(DEFAULT_ALLOWED_YEARS)
        else:
            self.allowed_years = {str(y) for y in allowed_years}
        logger.debug(f"Allowed years: {sorted(self.allowed_years)}")
        self._cancel_event = threading.Event()
        self._progress_lock = threading.Lock()
        self._progress_count = 0
        # (username, password) pairs the site has accepted / rejected.
        self._logged_in_as = None
        self._rejected_login = None

    @property
    def cancelled(self):
        """True once cancel() has been called."""
        return self._cancel_event.is_set()

    def cancel(self):
        """Ask the current run to stop. Safe to call from any thread.

        No new requests are started and backoff waits end early. A request
        already on the wire finishes (or times out) and its result is dropped.
        """
        logger.info("Cancellation requested")
        self._cancel_event.set()

    def _wait(self, seconds):
        """Sleep for up to `seconds`. Returns True if the run was cancelled."""
        # The sleep runs on a helper thread so that cancel() can cut it short.
        sleeper = threading.Thread(target=time.sleep, args=(seconds,), daemon=True)
        sleeper.start()
        while sleeper.is_alive() and not self.cancelled:
            sleeper.join(CANCEL_POLL_SECONDS)
        return self.cancelled

    def _request_with_retry(self, method, url, **kwargs):
        """Perform a GET/POST with a timeout, backing off on 403s and 5xx errors.

        Makes at most LOGIN_ATTEMPTS attempts. Returns a (response, error)
        tuple; response is None when the last attempt raised, or when the run
        was cancelled (both values are then None).
        """
        kwargs.setdefault("timeout", REQUEST_TIMEOUT)
        method = method.upper()
        send = self.session.get if method == "GET" else self.session.post
        last_error = None
        for attempt in range(1, LOGIN_ATTEMPTS + 1):
            if self.cancelled:
                return None, None
            try:
                response = send(url, **kwargs)
            except (
                requests.RequestException,
                # cloudscraper raises these for challenges it cannot solve.
                CloudflareException,
                CaptchaException,
            ) as exc:
                last_error = exc
                logger.warning(
                    f"{method} {url} failed (attempt {attempt}/{LOGIN_ATTEMPTS}): {exc}"
                )
            else:
                if not _is_retryable(response):
                    return response, None
                logger.warning(
                    f"{method} {url} returned HTTP {response.status_code} "
                    f"(attempt {attempt}/{LOGIN_ATTEMPTS})"
                )
                if attempt == LOGIN_ATTEMPTS:
                    return response, None
            if attempt < LOGIN_ATTEMPTS:
                delay = min(
                    LOGIN_BACKOFF_SECONDS * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS
                )
                logger.info(f"Retrying {method} {url} in {delay}s...")
                if self._wait(delay):
                    return None, None
        return None, last_error

    def _ensure_login(self, username, password):
        """Log in unless this session already has; same return as _login.

        Rejected credentials are remembered so a module queue does not keep
        resubmitting them and lock the account out. Other failures are retried
        on the next call.
        """
        credentials = (username, password)
        if self._logged_in_as == credentials:
            logger.debug("Reusing the existing login")
            return None
        if self._rejected_login == credentials:
            logger.error("Not resubmitting credentials the site already rejected")
            return INVALID_CREDENTIALS_ERROR
        if self._logged_in_as is not None:
            # A different account must not inherit the previous one's cookies.
            if self._logged_in_as[0] != username:
                self.session.cookies.clear()
            self._logged_in_as = None

        error = self._login(username, password)
        if error is None:
            self._logged_in_as = credentials
        elif error == INVALID_CREDENTIALS_ERROR:
            self._rejected_login = credentials
        return error

    def _login(self, username, password):
        """Log in to the exam papers site.

        Returns None on success, CANCELLED_RESULT if the run was cancelled,
        otherwise an error message describing whether the request was blocked,
        the credentials were rejected, or the network failed.
        """
        if self.fetcher is not None:
            logger.info("Logging in through the browser session...")
            try:
                self.fetcher.login(self.url, username, password)
            except Exception as exc:
                if self.cancelled:
                    return CANCELLED_RESULT
                message = str(exc)
                logger.error(f"Browser login failed: {message}")
                if "invalid" in message.lower() or "credential" in message.lower():
                    return INVALID_CREDENTIALS_ERROR
                return f"Error: {message}"
            logger.info("Login successful")
            return None

        logger.info("Fetching login page...")
        login_page, error = self._request_with_retry("GET", self.url)
        if self.cancelled:
            return CANCELLED_RESULT
        if login_page is None:
            logger.error(f"Network error fetching login page: {error}")
            return f"Error: Network error fetching login page ({error})"
        logger.debug(f"Login page status code: {login_page.status_code}")
        logger.debug(f"Login page content length: {len(login_page.text)} bytes")

        if _looks_blocked(login_page):
            logger.error("Login page blocked by Cloudflare/WAF")
            logger.debug(f"Response headers: {dict(login_page.headers)}")
            return "Error: Blocked by Cloudflare/WAF while fetching login page"

        if login_page.status_code != 200:
            logger.error(f"Login page returned HTTP {login_page.status_code}")
            return f"Error: Unable to load login page (HTTP {login_page.status_code})"

        soup = BeautifulSoup(login_page.text, "html.parser")
        logger.debug("Parsed login page HTML with BeautifulSoup")

        if not _login_form_present(login_page.text):
            # No user login form. A logged-in page and an error page both land
            # here, so check the error markers before declaring success.
            lowered = (login_page.text or "").lower()
            for marker in LOGIN_ERROR_MARKERS:
                if marker in lowered:
                    logger.error(f"Login failed: site reported '{marker}'")
                    return INVALID_CREDENTIALS_ERROR
            logger.info(
                "No login form found - already authenticated or login not required"
            )
            return None

        form_build_id_input = soup.find("input", {"name": "form_build_id"})
        if not form_build_id_input:
            logger.error("Login form detected but no form_build_id to submit")
            return "Error: Login form missing form_build_id"

        logger.info("Login form detected, proceeding with authentication")
        form_build_id = form_build_id_input["value"]
        logger.debug(f"Extracted form_build_id: {form_build_id[:10]}...")

        login_data = {
            "name": username,
            "pass": password,
            "form_id": "user_login",
            "form_build_id": form_build_id,
        }
        logger.debug("Prepared login payload")

        logger.info("Submitting login credentials...")
        res, error = self._request_with_retry("POST", self.url, data=login_data)
        if self.cancelled:
            return CANCELLED_RESULT
        if res is None:
            logger.error(f"Network error during login: {error}")
            return f"Error: Network error during login ({error})"
        logger.debug(f"Login response status code: {res.status_code}")
        logger.debug(f"Login response content length: {len(res.text)} bytes")

        if _looks_blocked(res):
            logger.error("Login POST blocked by Cloudflare/WAF")
            logger.debug(f"Response headers: {dict(res.headers)}")
            return "Error: Blocked by Cloudflare/WAF during login"

        body = res.text or ""
        lowered = body.lower()
        if _login_form_present(body):
            logger.error("Login failed: login form still present in response")
            return INVALID_CREDENTIALS_ERROR
        for marker in LOGIN_ERROR_MARKERS:
            if marker in lowered:
                logger.error(f"Login failed: site reported '{marker}'")
                return INVALID_CREDENTIALS_ERROR

        logger.info("Login successful")
        return None

    def _fetch_results(self, module_code):
        """Fetch the results page for a module.

        Returns (response, None) on success, otherwise (None, message).
        """
        exam_data = {"code_value_1": module_code}
        logger.debug(f"Exam query parameters: {exam_data}")

        logger.info(f"Fetching exam papers for module {module_code}...")
        if self.fetcher is not None:
            try:
                res = self.fetcher.get(self.url, params=exam_data)
            except Exception as exc:
                if self.cancelled:
                    return None, CANCELLED_RESULT
                logger.error(f"Browser fetch failed: {exc}")
                return None, f"Error: {exc}"
            if self.cancelled:
                return None, CANCELLED_RESULT
            if _looks_blocked(res):
                logger.error("Exam papers page blocked by Cloudflare/WAF")
                self._logged_in_as = None
                return (
                    None,
                    "Error: Blocked by Cloudflare/WAF while fetching exam papers",
                )
            if res.status_code != 200:
                logger.error(f"Failed to fetch exam papers: HTTP {res.status_code}")
                return None, "Error: Unable to fetch exam papers"
            return res, None

        res, error = self._request_with_retry("GET", self.url, params=exam_data)
        if self.cancelled:
            return None, CANCELLED_RESULT
        if res is None:
            logger.error(f"Network error fetching exam papers: {error}")
            return None, f"Error: Network error fetching exam papers ({error})"
        logger.debug(f"Exam papers response status code: {res.status_code}")
        logger.debug(f"Exam papers response URL: {res.url}")

        if _looks_blocked(res):
            logger.error("Exam papers page blocked by Cloudflare/WAF")
            # A 403 can also mean the session lapsed: check the login next time.
            self._logged_in_as = None
            return None, "Error: Blocked by Cloudflare/WAF while fetching exam papers"

        if res.status_code != 200:
            logger.error(f"Failed to fetch exam papers: HTTP {res.status_code}")
            return None, "Error: Unable to fetch exam papers"

        return res, None

    def _find_paper_links(self, html):
        """Return the unique absolute PDF URLs linked from a results page."""
        soup = BeautifulSoup(html, "html.parser")
        logger.info("Scanning page for PDF download links...")

        papers = []
        seen = set()
        all_links = soup.find_all("a", href=True)
        logger.debug(f"Found {len(all_links)} total links on page")

        for a_tag in all_links:
            href = a_tag["href"]
            if not href:
                continue
            # Resolve relative hrefs against the exam papers page.
            resolved = urljoin(self.url, href)
            if resolved.split("?")[0].lower().endswith(".pdf") and resolved not in seen:
                seen.add(resolved)
                papers.append(resolved)
                logger.debug(f"Found PDF link: {resolved}")

        return papers

    def start(self, username, password, module_code, output_folder):
        """Download one module's papers, logging in first if necessary.

        Returns True on success, CANCELLED_RESULT if cancel() stopped the run
        before it completed, otherwise a message describing the problem.
        """
        if self.cancelled:
            logger.info(f"Run cancelled, not starting module: {module_code}")
            return CANCELLED_RESULT

        logger.info("=" * 50)
        logger.info(f"Starting scraper for module: {module_code}")
        logger.info("=" * 50)
        logger.debug(f"Username: {username[:4]}****")
        logger.debug(f"Output folder: {output_folder}")

        login_error = self._ensure_login(username, password)
        if self.cancelled:
            return CANCELLED_RESULT
        if login_error:
            return login_error

        # The module code becomes a directory name, so it must stay inside the
        # output folder.
        safe_module_code = _safe_module_code(module_code)
        if not safe_module_code:
            logger.error(f"Invalid module code for output path: {module_code!r}")
            return "Error: Invalid module code"

        res, fetch_error = self._fetch_results(module_code)
        if fetch_error:
            return fetch_error
        papers = self._find_paper_links(res.text)

        # The login is reused between modules, so it may have expired since.
        if not papers and _login_form_present(res.text):
            logger.warning("Login form on the results page, logging in again")
            self._logged_in_as = None
            login_error = self._ensure_login(username, password)
            if self.cancelled:
                return CANCELLED_RESULT
            if login_error:
                return login_error
            res, fetch_error = self._fetch_results(module_code)
            if fetch_error:
                return fetch_error
            papers = self._find_paper_links(res.text)

        if not papers:
            logger.warning(f"No papers found for module {module_code}")
            return "No papers found for this module"

        logger.info(f"Found {len(papers)} PDF papers to download")

        # Download the papers
        output_path = os.path.join(output_folder, safe_module_code, "papers")
        logger.info(f"Preparing to download papers to: {output_path}")

        if self.cancelled:
            return CANCELLED_RESULT

        # Create the output directory if it doesn't exist
        if not os.path.exists(output_path):
            os.makedirs(output_path)
            logger.info(f"Created output directory: {output_path}")
        else:
            logger.debug(f"Output directory already exists: {output_path}")

        # Filter papers by the leading 4-digit year in the filename
        allowed_years = self.allowed_years
        filtered_papers = []
        for paper in papers:
            filename = _clean_filename(paper)
            year_match = re.match(r"^(\d{4})", filename)
            if year_match and year_match.group(1) in allowed_years:
                filtered_papers.append(paper)
                logger.debug(
                    f"Including paper for year {year_match.group(1)}: {filename}"
                )
            else:
                logger.debug(f"Excluding paper (year not in allowed range): {filename}")

        if not filtered_papers:
            logger.warning(
                f"No papers found for module {module_code} in years {min(allowed_years)}-{max(allowed_years)}"
            )
            return f"No papers found for this module in years {min(allowed_years)}-{max(allowed_years)}"

        # Download papers in parallel on a bounded pool of threads
        total = len(filtered_papers)
        results = []
        results_lock = threading.Lock()
        with self._progress_lock:
            self._progress_count = 0
        logger.info(f"Starting parallel download of {total} papers...")

        def progress_update():
            # The callback runs under the lock so counts are reported in order.
            with self._progress_lock:
                self._progress_count += 1
                logger.debug(f"Download progress: {self._progress_count}/{total}")
                callback = getattr(self, "progress_callback", None)
                if callable(callback):
                    callback(self._progress_count, total)

        def download_worker(paper):
            try:
                outcome = self.download_paper(
                    paper, output_folder, safe_module_code, progress_update
                )
            except Exception as exc:  # keep one bad paper from killing the batch
                logger.error(f"Unexpected error downloading {paper}: {exc}")
                outcome = False
            with results_lock:
                results.append((paper, outcome))

        # Leaving the block waits for every task. After cancel() the queued ones
        # return immediately.
        with ThreadPoolExecutor(
            max_workers=MAX_DOWNLOAD_WORKERS, thread_name_prefix="paper-download"
        ) as pool:
            for paper in filtered_papers:
                pool.submit(download_worker, paper)

        succeeded_papers = [paper for paper, ok in results if ok]
        # None marks a paper skipped because of cancel(); False is a failure.
        cancelled_papers = [paper for paper, ok in results if ok is None]
        failed_papers = [paper for paper, ok in results if not ok and ok is not None]
        completed = len(results)

        if cancelled_papers:
            logger.info(
                f"Cancelled module {module_code}: {len(succeeded_papers)} of "
                f"{total} downloaded"
            )
            return CANCELLED_RESULT

        logger.info("=" * 50)
        logger.info(
            f"{len(succeeded_papers)} of {total} downloaded, {len(failed_papers)} failed"
        )
        logger.info(f"Scraping completed for module: {module_code}")
        logger.info("=" * 50)

        if failed_papers or completed != total:
            failed_names = ", ".join(_clean_filename(paper) for paper in failed_papers)
            logger.error(f"Failed downloads ({len(failed_papers)}): {failed_names}")
            return (
                f"Error: {len(succeeded_papers)} of {total} downloaded, "
                f"{len(failed_papers)} failed: {failed_names}"
            )

        return True

    def download_paper(self, url, output_folder, module_code, progress_update=None):
        """Download a single paper.

        Returns True when the paper was downloaded or was already present,
        False when the download failed, and None when the run was cancelled
        before the paper was saved.
        """
        if self.cancelled:
            return None

        filename = _clean_filename(url)
        file_path = os.path.join(
            output_folder, _safe_module_code(module_code), "papers", filename
        )

        logger.debug(f"Starting download: {filename}")
        logger.debug(f"Source URL: {url}")

        # Check before the request: no point re-fetching an existing paper.
        if os.path.isfile(file_path):
            logger.info(f"Paper already exists, skipping: {filename}")
            if progress_update:
                progress_update()
            return True

        if self.fetcher is not None:
            try:
                ok = self.fetcher.download(url, file_path)
            except Exception as exc:
                logger.error(f"Browser download failed for {filename}: {exc}")
                ok = False
            if self.cancelled:
                logger.info(f"Download cancelled: {filename}")
                return None
            if ok:
                logger.info(f"Successfully downloaded: {filename}")
            else:
                logger.error(f"Failed to download {filename}")
            if progress_update:
                progress_update()
            return bool(ok)

        response, error = self._request_with_retry("GET", url)
        if self.cancelled:
            logger.info(f"Download cancelled: {filename}")
            return None
        if response is None:
            logger.error(f"Network error downloading {filename}: {error}")
            logger.debug(f"Failed URL: {url}")
            if progress_update:
                progress_update()
            return False

        logger.debug(f"Download response status: {response.status_code} for {filename}")

        if response.status_code != 200:
            logger.error(f"Failed to download {filename}: HTTP {response.status_code}")
            logger.debug(f"Failed URL: {url}")
            if progress_update:
                progress_update()
            return False

        content_length = len(response.content)
        logger.debug(f"Downloaded {content_length} bytes for {filename}")

        logger.debug(f"Writing file to: {file_path}")
        try:
            with open(file_path, "wb") as f:
                f.write(response.content)
        except OSError as exc:
            logger.error(f"Failed to write {filename}: {exc}")
            if progress_update:
                progress_update()
            return False

        logger.info(f"Successfully downloaded: {filename} ({content_length} bytes)")
        if progress_update:
            progress_update()
        return True
