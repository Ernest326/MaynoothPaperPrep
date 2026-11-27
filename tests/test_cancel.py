"""Tests for the scrape queue in the main window and its Cancel button."""

import threading
from typing import ClassVar

import pytest
from PySide6.QtCore import QSettings

import scraper

MODULES = ["ZZ101", "ZZ102", "ZZ103"]


class FakeScraper:
    """Stand-in for scraper.Scraper that records how the queue uses it."""

    instances: ClassVar[list] = []
    # Module code -> result. A missing module blocks until cancel() is called.
    results: ClassVar[dict] = {}

    def __init__(self, allowed_years=None, fetcher=None):
        self.fetcher = fetcher
        self.calls = []
        self.cancel_event = threading.Event()
        FakeScraper.instances.append(self)

    def start(self, username, password, module_code, output_folder):
        self.calls.append(module_code)
        if module_code in FakeScraper.results:
            result = FakeScraper.results[module_code]
            if isinstance(result, Exception):
                raise result
            return result
        assert self.cancel_event.wait(timeout=5), "cancel() was never called"
        return scraper.CANCELLED_RESULT

    def cancel(self):
        self.cancel_event.set()


@pytest.fixture
def dialogs(monkeypatch):
    """Capture the summary dialogs instead of showing them."""
    from ui import windows

    shown = []
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(
            windows.QMessageBox,
            kind,
            lambda parent, title, text, kind=kind: shown.append((kind, title, text)),
        )
    return shown


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    """A MainWindow isolated from the network, real settings and the keychain."""
    from ui import windows

    ini_path = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        windows, "QSettings", lambda *args: QSettings(ini_path, QSettings.IniFormat)
    )
    monkeypatch.setattr(windows, "keyring", None)
    monkeypatch.setattr(windows.ModelListWorker, "start", lambda self: None)
    FakeScraper.instances = []
    FakeScraper.results = {}
    monkeypatch.setattr(windows.scraper, "Scraper", FakeScraper)

    main_window = windows.MainWindow()
    qtbot.addWidget(main_window)
    main_window.username_input.setText("12345678")
    main_window.password_input.setText("hunter2")
    for code in MODULES:
        main_window._add_custom_module_item(code, checked=True)
    yield main_window
    if main_window.worker is not None:
        main_window.worker.cancel()
        main_window.worker.wait()
    main_window.close()


def assert_idle(window):
    assert window.start_button.isEnabled()
    assert window.start_button.text() == "Start"
    assert not window.cancel_button.isEnabled()


def test_cancel_button_is_disabled_when_idle(window):
    assert window.cancel_button.text() == "Cancel"
    assert_idle(window)


def test_queue_shares_one_scraper(window, qtbot, dialogs):
    FakeScraper.results = {code: True for code in MODULES}

    window.start_scraper()
    qtbot.waitUntil(lambda: bool(dialogs), timeout=5000)

    assert len(FakeScraper.instances) == 1
    assert FakeScraper.instances[0].calls == MODULES
    assert dialogs[0][1] == "Scraping complete"
    assert "3 of 3 modules completed." in dialogs[0][2]
    assert_idle(window)


def test_cancel_stops_the_queue_and_reports_it(window, qtbot, dialogs):
    FakeScraper.results = {"ZZ101": True}

    window.start_scraper()
    qtbot.waitUntil(
        lambda: FakeScraper.instances[0].calls == ["ZZ101", "ZZ102"], timeout=5000
    )
    assert window.cancel_button.isEnabled()
    window.cancel_button.click()
    qtbot.waitUntil(lambda: bool(dialogs), timeout=5000)

    assert FakeScraper.instances[0].calls == ["ZZ101", "ZZ102"]
    assert len(dialogs) == 1
    _, title, summary = dialogs[0]
    assert title == "Scraping cancelled"
    assert "Scraping cancelled." in summary
    assert "1 of 3 modules completed." in summary
    assert "ZZ101: OK" in summary
    assert "ZZ102: CANCELLED" in summary
    assert "ZZ103: CANCELLED — not started" in summary
    assert "FAILED" not in summary
    assert window.status_bar.currentMessage() == "Scraping cancelled"
    assert_idle(window)


def test_a_new_run_after_cancel_gets_a_fresh_scraper(window, qtbot, dialogs):
    window.start_scraper()
    window.cancel_button.click()
    qtbot.waitUntil(lambda: len(dialogs) == 1, timeout=5000)

    FakeScraper.results = {code: True for code in MODULES}
    window.start_scraper()
    qtbot.waitUntil(lambda: len(dialogs) == 2, timeout=5000)

    assert len(FakeScraper.instances) == 2
    assert FakeScraper.instances[1].calls == MODULES
    assert dialogs[1][1] == "Scraping complete"


def test_an_exception_fails_the_module_and_the_queue_continues(window, qtbot, dialogs):
    FakeScraper.results = {"ZZ101": OSError("disk full"), "ZZ102": True, "ZZ103": True}

    window.start_scraper()
    qtbot.waitUntil(lambda: bool(dialogs), timeout=5000)

    assert FakeScraper.instances[0].calls == MODULES
    kind, _, summary = dialogs[0]
    assert kind == "warning"
    assert "ZZ101: FAILED — Error: Unexpected error (disk full)" in summary
    assert_idle(window)
