"""Command line interface: ``maynooth-prep``."""

import argparse
import getpass
import importlib.util
import logging
import os
import re
import sys

import requests

from . import storage
from .scraper import DEFAULT_ALLOWED_YEARS, Scraper
from .years import expand_year_token, split_year_tokens

logger = logging.getLogger(__name__)

USERNAME_ENV = "MAYNOOTH_USERNAME"
PASSWORD_ENV = "MAYNOOTH_PASSWORD"
DEFAULT_OUTPUT = "papers"
# Looser than the UI's pattern: the catalogue also holds codes such as
# ALIS610, HY2001 and GY699GA. The code becomes a directory name.
MODULE_CODE_PATTERN = re.compile(r"[A-Z0-9]+")
# Retrying other modules after this result risks locking the account.
INVALID_CREDENTIALS = "Error: Invalid credentials"

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


def module_code(text):
    """argparse type: normalise and validate a module code."""
    code = text.strip().upper()
    if not MODULE_CODE_PATTERN.fullmatch(code):
        raise argparse.ArgumentTypeError(
            f"invalid module code {text!r} (expected something like CS401)"
        )
    return code


def year_selection(text):
    """argparse type: parse '2023-2026' or '2021,2023' into year strings.

    Unlike the UI field, a bad value is an error rather than a silent fallback
    to the default years.
    """
    years = []
    for token in split_year_tokens(text):
        expanded = expand_year_token(token)
        if not expanded:
            raise argparse.ArgumentTypeError(
                f"invalid year or range {token!r} (expected e.g. 2023-2026)"
            )
        years.extend(expanded)
    if not years:
        raise argparse.ArgumentTypeError("no years given")
    return list(dict.fromkeys(years))


def build_parser():
    """Build the ``maynooth-prep`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="maynooth-prep",
        description="Download Maynooth University past exam papers.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="enable DEBUG level logging (default: INFO)",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    scrape = commands.add_parser(
        "scrape",
        help="download exam papers for one or more modules",
        description=(
            "Download exam papers into OUT/<code>/papers/. "
            f"The password is read from --password, then ${PASSWORD_ENV}, "
            "and is otherwise prompted for."
        ),
    )
    scrape.add_argument(
        "codes",
        nargs="+",
        type=module_code,
        metavar="CODE",
        help="module code, e.g. CS401",
    )
    scrape.add_argument(
        "--years",
        type=year_selection,
        help=(
            "years to download, e.g. 2023-2026 or 2021,2023 "
            f"(default: {DEFAULT_ALLOWED_YEARS[0]}-{DEFAULT_ALLOWED_YEARS[-1]})"
        ),
    )
    scrape.add_argument(
        "--out",
        default=DEFAULT_OUTPUT,
        help="output folder (default: ./%(default)s)",
    )
    scrape.add_argument(
        "--username",
        help=f"student ID (default: ${USERNAME_ENV}, otherwise prompted for)",
    )
    scrape.add_argument(
        "--password",
        help=(
            "account password; visible in shell history and process lists, "
            f"so prefer ${PASSWORD_ENV} or the prompt"
        ),
    )
    scrape.set_defaults(handler=run_scrape)

    modules = commands.add_parser(
        "modules",
        help="regenerate the module catalogue (util/modules.json)",
        description="Fetch the module catalogue from the university website.",
    )
    modules.add_argument(
        "--out",
        help="file to write (default: util/modules.json in the source checkout)",
    )
    modules.set_defaults(handler=run_modules)

    return parser


def _error(message):
    print(message, file=sys.stderr)


def _resolve_credentials(args):
    """Return (username, password) from options, environment or prompts."""
    username = args.username or os.environ.get(USERNAME_ENV)
    if not username:
        username = input("Student ID: ")
    password = args.password or os.environ.get(PASSWORD_ENV)
    if not password:
        password = getpass.getpass("Password: ")
    return username.strip(), password


def _scrape_all(args, username, password, codes, scraper):
    """Run the module loop with one shared scraper. Returns an exit code."""
    failures = 0
    for index, code in enumerate(codes):
        try:
            # True on success, otherwise a message describing the failure.
            result = scraper.start(username, password, code, args.out)
        except OSError as exc:
            result = f"Error: {exc}"

        if result is True:
            print(f"{code}: OK ({storage.papers_dir(args.out, code)})")
            continue

        failures += 1
        _error(f"{code}: {result}")
        if result == INVALID_CREDENTIALS:
            skipped = codes[index + 1 :]
            if skipped:
                _error(f"Not attempted: {', '.join(skipped)}")
                failures += len(skipped)
            break

    print(f"{len(codes) - failures} of {len(codes)} modules succeeded")
    return EXIT_FAILURE if failures else EXIT_OK


def _run_with_browser(args, username, password, codes):
    """Run the scrape through a hidden QtWebEngine session."""
    import threading

    from platformdirs import user_data_dir
    from PySide6.QtWidgets import QApplication

    from ui.browser import BrowserSession

    app = QApplication.instance() or QApplication([])
    session = BrowserSession(
        storage_path=user_data_dir("MaynoothPaperPrep", "MaynoothPaperPrep")
    )
    scraper = Scraper(allowed_years=args.years, fetcher=session)
    outcome = {}

    def worker():
        try:
            outcome["code"] = _scrape_all(args, username, password, codes, scraper)
        except Exception as exc:  # keep the event loop alive to report the error
            _error(f"Error: {exc}")
            outcome["code"] = EXIT_FAILURE
        finally:
            app.quit()

    threading.Thread(target=worker, daemon=True).start()
    app.exec()
    session.close()
    return outcome.get("code", EXIT_FAILURE)


def run_scrape(args):
    """Download papers for every requested module and print a summary."""
    try:
        username, password = _resolve_credentials(args)
    except EOFError:
        username = password = ""
    if not username or not password:
        _error("Error: a student ID and password are required")
        return EXIT_USAGE

    codes = list(dict.fromkeys(args.codes))
    try:
        return _run_with_browser(args, username, password, codes)
    except ImportError:
        # No Qt available: fall back to the plain HTTP client.
        return _scrape_all(
            args, username, password, codes, Scraper(allowed_years=args.years)
        )


def _load_module_scraper():
    """Import util/module_scraper.py, which lives outside the package."""
    path = storage.PROJECT_ROOT / "util" / "module_scraper.py"
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found; 'modules' needs a source checkout of the project"
        )
    spec = importlib.util.spec_from_file_location("maynooth_module_scraper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_modules(args):
    """Fetch the module catalogue and write it to disk."""
    try:
        module_scraper = _load_module_scraper()
        links = module_scraper.fetch_departments()
        modules = module_scraper.fetch_modules(links)
        if not modules:
            # A blocked or redesigned site must not wipe the existing file.
            _error("Error: no modules found; the catalogue was left unchanged")
            return EXIT_FAILURE
        path = storage.save_modules(modules, args.out)
    except (OSError, requests.RequestException) as exc:
        _error(f"Error: {exc}")
        return EXIT_FAILURE

    print(f"Wrote {len(modules)} modules to {path}")
    return EXIT_OK


def main(argv=None):
    """Run the CLI and return the process exit code."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(levelname)s: %(message)s",
    )
    try:
        return args.handler(args)
    except KeyboardInterrupt:
        _error("Interrupted")
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
