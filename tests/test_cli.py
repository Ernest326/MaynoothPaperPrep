"""Tests for the maynooth-prep command line interface."""

import json
from typing import ClassVar

import pytest
import requests

from maynoothprep import cli, storage


class FakeScraper:
    """Records Scraper calls and returns a scripted result per module."""

    calls: ClassVar[list] = []
    results: ClassVar[dict] = {}

    def __init__(self, allowed_years=None):
        self.allowed_years = allowed_years

    def start(self, username, password, code, out):
        self.calls.append((username, password, code, out, self.allowed_years))
        result = self.results.get(code, True)
        if isinstance(result, BaseException):
            raise result
        return result


@pytest.fixture
def fake_scraper(monkeypatch):
    monkeypatch.setattr(FakeScraper, "calls", [])
    monkeypatch.setattr(FakeScraper, "results", {})
    monkeypatch.setattr(cli, "Scraper", FakeScraper)
    # Keep the tests off QtWebEngine: run the plain loop with the fake scraper.
    monkeypatch.setattr(
        cli,
        "_run_with_browser",
        lambda args, username, password, codes: cli._scrape_all(
            args, username, password, codes, FakeScraper(allowed_years=args.years)
        ),
    )
    return FakeScraper


@pytest.fixture(autouse=True)
def no_ambient_credentials(monkeypatch):
    """Keep real credentials and interactive prompts out of the tests."""
    monkeypatch.delenv(cli.USERNAME_ENV, raising=False)
    monkeypatch.delenv(cli.PASSWORD_ENV, raising=False)

    def unexpected_prompt(*args):
        raise AssertionError("unexpected prompt")

    monkeypatch.setattr("builtins.input", unexpected_prompt)
    monkeypatch.setattr(cli.getpass, "getpass", unexpected_prompt)


CREDENTIALS = ["--username", "12345678", "--password", "hunter2"]


def test_parses_the_documented_scrape_command():
    args = cli.build_parser().parse_args(
        ["scrape", "CS401", "CS422", "--years", "2023-2026", "--out", "./papers"]
    )

    assert args.codes == ["CS401", "CS422"]
    assert args.years == ["2023", "2024", "2025", "2026"]
    assert args.out == "./papers"
    assert args.username is None
    assert args.password is None


def test_scrape_defaults():
    args = cli.build_parser().parse_args(["scrape", "cs401"])

    assert args.codes == ["CS401"]
    assert args.years is None
    assert args.out == "papers"


def test_years_accept_lists_and_drop_duplicates():
    assert cli.year_selection("2021, 2023,2021-2022") == ["2021", "2023", "2022"]


@pytest.mark.parametrize(
    "code", ["CS401", "ALIS610", "HY2001", "GY699GA", "EP102EE", "AC155L"]
)
def test_accepts_catalogue_code_shapes(code):
    assert cli.module_code(code) == code


def test_accepts_every_code_in_the_shipped_catalogue():
    for module in storage.load_modules():
        assert cli.module_code(module["code"]) == module["code"]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["scrape"],
        ["scrape", "../evil"],
        ["scrape", "CS401,CS422"],
        ["scrape", ""],
        ["scrape", "CS401", "--years", ""],
        ["scrape", "CS401", "--years", "20-21"],
        ["scrape", "CS401", "--years", "2023,abcd"],
        ["unknown"],
    ],
)
def test_rejects_bad_arguments(argv, capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(argv)

    assert excinfo.value.code == cli.EXIT_USAGE
    assert "usage:" in capsys.readouterr().err


def test_help_lists_the_commands(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--help"])

    output = capsys.readouterr().out
    assert excinfo.value.code == 0
    assert "scrape" in output
    assert "modules" in output


def test_scrape_help_lists_the_options(capsys):
    with pytest.raises(SystemExit):
        cli.main(["scrape", "--help"])

    output = capsys.readouterr().out
    for option in ("CODE", "--years", "--out", "--username", "--password"):
        assert option in output


def test_scrape_runs_each_module_once(fake_scraper, capsys):
    argv = ["scrape", "CS401", "CS422", "cs401", "--years", "2024", "--out", "o"]

    assert cli.main(argv + CREDENTIALS) == cli.EXIT_OK

    assert fake_scraper.calls == [
        ("12345678", "hunter2", "CS401", "o", ["2024"]),
        ("12345678", "hunter2", "CS422", "o", ["2024"]),
    ]
    assert "2 of 2 modules succeeded" in capsys.readouterr().out


def test_scrape_continues_after_a_failed_module(fake_scraper, capsys):
    fake_scraper.results = {"CS401": "No papers found for this module"}

    code = cli.main(["scrape", "CS401", "CS422"] + CREDENTIALS)

    assert code == cli.EXIT_FAILURE
    assert [call[2] for call in fake_scraper.calls] == ["CS401", "CS422"]
    captured = capsys.readouterr()
    assert "CS401: No papers found for this module" in captured.err
    assert "1 of 2 modules succeeded" in captured.out


def test_scrape_stops_after_rejected_credentials(fake_scraper, capsys):
    fake_scraper.results = {"CS401": cli.INVALID_CREDENTIALS}

    code = cli.main(["scrape", "CS401", "CS422"] + CREDENTIALS)

    assert code == cli.EXIT_FAILURE
    assert [call[2] for call in fake_scraper.calls] == ["CS401"]
    captured = capsys.readouterr()
    assert "Not attempted: CS422" in captured.err
    assert "0 of 2 modules succeeded" in captured.out


def test_scrape_reports_a_filesystem_error(fake_scraper, capsys):
    fake_scraper.results = {"CS401": PermissionError("read-only folder")}

    assert cli.main(["scrape", "CS401"] + CREDENTIALS) == cli.EXIT_FAILURE
    assert "read-only folder" in capsys.readouterr().err


def test_credentials_come_from_the_environment(fake_scraper, monkeypatch):
    monkeypatch.setenv(cli.USERNAME_ENV, "87654321")
    monkeypatch.setenv(cli.PASSWORD_ENV, "from-env")

    assert cli.main(["scrape", "CS401"]) == cli.EXIT_OK
    assert fake_scraper.calls[0][:2] == ("87654321", "from-env")


def test_options_override_the_environment(fake_scraper, monkeypatch):
    monkeypatch.setenv(cli.USERNAME_ENV, "87654321")
    monkeypatch.setenv(cli.PASSWORD_ENV, "from-env")

    assert cli.main(["scrape", "CS401"] + CREDENTIALS) == cli.EXIT_OK
    assert fake_scraper.calls[0][:2] == ("12345678", "hunter2")


def test_credentials_are_prompted_for(fake_scraper, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: " 12345678 ")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "typed")

    assert cli.main(["scrape", "CS401"]) == cli.EXIT_OK
    assert fake_scraper.calls[0][:2] == ("12345678", "typed")


def test_closed_stdin_is_a_usage_error(fake_scraper, monkeypatch):
    def closed(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)

    assert cli.main(["scrape", "CS401"]) == cli.EXIT_USAGE
    assert fake_scraper.calls == []


def test_interrupt_returns_130(fake_scraper):
    fake_scraper.results = {"CS401": KeyboardInterrupt()}

    code = cli.main(["scrape", "CS401"] + CREDENTIALS)

    assert code == cli.EXIT_INTERRUPTED


class FakeModuleScraper:
    def __init__(self, modules=None, error=None):
        self.modules = modules or []
        self.error = error

    def fetch_departments(self):
        if self.error:
            raise self.error
        return ["department"]

    def fetch_modules(self, links):
        return self.modules


def test_module_scraper_loads_from_the_checkout():
    module = cli._load_module_scraper()

    assert callable(module.fetch_departments)
    assert callable(module.fetch_modules)


def test_modules_writes_the_catalogue(monkeypatch, tmp_path):
    entries = [{"index": "CS401", "name": "A"}]
    monkeypatch.setattr(cli, "_load_module_scraper", lambda: FakeModuleScraper(entries))
    out = tmp_path / "modules.json"

    assert cli.main(["modules", "--out", str(out)]) == cli.EXIT_OK
    assert json.loads(out.read_text(encoding="utf-8")) == entries


def test_modules_defaults_to_the_shipped_catalogue(monkeypatch, tmp_path):
    target = tmp_path / "modules.json"
    monkeypatch.setattr(storage, "MODULES_JSON", target)
    monkeypatch.setattr(
        cli,
        "_load_module_scraper",
        lambda: FakeModuleScraper([{"index": "CS401"}]),
    )

    assert cli.main(["modules"]) == cli.EXIT_OK
    assert target.is_file()


@pytest.mark.parametrize("error", [None, requests.ConnectionError("connection reset")])
def test_modules_failure_keeps_the_existing_file(monkeypatch, tmp_path, error):
    monkeypatch.setattr(
        cli, "_load_module_scraper", lambda: FakeModuleScraper(error=error)
    )
    out = tmp_path / "modules.json"
    out.write_text("original", encoding="utf-8")

    assert cli.main(["modules", "--out", str(out)]) == cli.EXIT_FAILURE
    assert out.read_text(encoding="utf-8") == "original"


def test_modules_outside_a_checkout_fails_cleanly(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(storage, "PROJECT_ROOT", tmp_path)

    assert cli.main(["modules"]) == cli.EXIT_FAILURE
    assert "source checkout" in capsys.readouterr().err
