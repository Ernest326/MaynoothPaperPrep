import datetime
import logging
import os
import re
import threading
import time
from urllib.parse import unquote, urljoin

import cloudscraper
import requests
from bs4 import BeautifulSoup

from .storage import paper_path, papers_dir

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

logger = logging.getLogger(__name__)

# Timeout applied to every HTTP request (seconds).
REQUEST_TIMEOUT = 30
# Login page/credentials are retried a few times: the site intermittently
# answers with a Cloudflare challenge that clears after a short wait.
LOGIN_ATTEMPTS = 3
LOGIN_BACKOFF_SECONDS = 5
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
    def __init__(self, allowed_years=None):
        logger.debug("Initializing Scraper instance")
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

    def _request_with_retry(self, method, url, **kwargs):
        """Perform a GET/POST with a timeout, retrying blocks and 5xx errors.

        Returns a (response, error) tuple; response is None only when every
        attempt raised a requests exception.
        """
        kwargs.setdefault("timeout", REQUEST_TIMEOUT)
        send = self.session.get if method.upper() == "GET" else self.session.post
        last_error = None
        for attempt in range(1, LOGIN_ATTEMPTS + 1):
            try:
                response = send(url, **kwargs)
            except requests.RequestException as exc:
                last_error = exc
                logger.warning(
                    f"{method.upper()} {url} failed (attempt {attempt}/{LOGIN_ATTEMPTS}): {exc}"
                )
            else:
                retryable = _looks_blocked(response) or response.status_code >= 500
                if not retryable:
                    return response, None
                logger.warning(
                    f"{method.upper()} {url} returned HTTP {response.status_code} "
                    f"(attempt {attempt}/{LOGIN_ATTEMPTS})"
                )
                if attempt == LOGIN_ATTEMPTS:
                    return response, None
            if attempt < LOGIN_ATTEMPTS:
                delay = LOGIN_BACKOFF_SECONDS * attempt
                logger.info(f"Retrying {method.upper()} {url} in {delay}s...")
                time.sleep(delay)
        return None, last_error

    def _login(self, username, password):
        """Log in to the exam papers site.

        Returns None on success, otherwise an error message describing whether
        the request was blocked, the credentials were rejected, or the network
        failed.
        """
        logger.info("Fetching login page...")
        login_page, error = self._request_with_retry("GET", self.url)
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
                    return "Error: Invalid credentials"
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
            return "Error: Invalid credentials"
        for marker in LOGIN_ERROR_MARKERS:
            if marker in lowered:
                logger.error(f"Login failed: site reported '{marker}'")
                return "Error: Invalid credentials"

        logger.info("Login successful")
        return None

    def start(self, username, password, module_code, output_folder):
        logger.info("=" * 50)
        logger.info(f"Starting scraper for module: {module_code}")
        logger.info("=" * 50)
        logger.debug(f"Username: {username[:4]}****")
        logger.debug(f"Output folder: {output_folder}")

        login_error = self._login(username, password)
        if login_error:
            return login_error

        # The module code becomes a directory name, so it must stay inside the
        # output folder.
        safe_module_code = _safe_module_code(module_code)
        if not safe_module_code:
            logger.error(f"Invalid module code for output path: {module_code!r}")
            return "Error: Invalid module code"

        # Fetch the exam papers
        exam_data = {"code_value_1": module_code}
        logger.debug(f"Exam query parameters: {exam_data}")

        logger.info(f"Fetching exam papers for module {module_code}...")
        res, error = self._request_with_retry("GET", self.url, params=exam_data)
        if res is None:
            logger.error(f"Network error fetching exam papers: {error}")
            return f"Error: Network error fetching exam papers ({error})"
        logger.debug(f"Exam papers response status code: {res.status_code}")
        logger.debug(f"Exam papers response URL: {res.url}")

        if _looks_blocked(res):
            logger.error("Exam papers page blocked by Cloudflare/WAF")
            return "Error: Blocked by Cloudflare/WAF while fetching exam papers"

        if res.status_code != 200:
            logger.error(f"Failed to fetch exam papers: HTTP {res.status_code}")
            return "Error: Unable to fetch exam papers"

        soup = BeautifulSoup(res.text, "html.parser")
        logger.info("Exam papers page fetched and parsed successfully")

        # Find the download links for the papers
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

        if not papers:
            logger.warning(f"No papers found for module {module_code}")
            return "No papers found for this module"

        logger.info(f"Found {len(papers)} PDF papers to download")

        # Download the papers
        output_path = papers_dir(output_folder, safe_module_code)
        logger.info(f"Preparing to download papers to: {output_path}")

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

        # Download papers in parallel using threads
        threads = []
        self._progress_count = 0
        total = len(filtered_papers)
        results = []
        results_lock = threading.Lock()
        logger.info(f"Starting parallel download of {total} papers...")

        def progress_update():
            self._progress_count += 1
            logger.debug(f"Download progress: {self._progress_count}/{total}")
            if hasattr(self, "progress_callback") and callable(self.progress_callback):
                self.progress_callback(self._progress_count, total)

        def download_worker(paper):
            try:
                succeeded = self.download_paper(
                    paper, output_folder, safe_module_code, progress_update
                )
            except Exception as exc:  # keep one bad paper from killing the batch
                logger.error(f"Unexpected error downloading {paper}: {exc}")
                succeeded = False
            with results_lock:
                results.append((paper, bool(succeeded)))

        for i, paper in enumerate(filtered_papers):
            logger.debug(
                f"Creating download thread {i+1}/{total} for: {_clean_filename(paper)}"
            )
            thread = threading.Thread(
                target=download_worker,
                args=(paper,),
            )
            threads.append(thread)
            thread.start()

        logger.debug(f"All {len(threads)} download threads started")

        # Wait for all threads to complete
        logger.info("Waiting for all downloads to complete...")
        for i, thread in enumerate(threads):
            thread.join()
            logger.debug(f"Thread {i+1}/{len(threads)} completed")

        succeeded_papers = [paper for paper, ok in results if ok]
        failed_papers = [paper for paper, ok in results if not ok]
        completed = len(results)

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
        False when the download failed.
        """
        filename = _clean_filename(url)
        file_path = paper_path(output_folder, _safe_module_code(module_code), filename)

        logger.debug(f"Starting download: {filename}")
        logger.debug(f"Source URL: {url}")

        # Check before the request: no point re-fetching an existing paper.
        if os.path.isfile(file_path):
            logger.info(f"Paper already exists, skipping: {filename}")
            if progress_update:
                progress_update()
            return True

        try:
            response = self.session.get(url, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as exc:
            logger.error(f"Network error downloading {filename}: {exc}")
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
