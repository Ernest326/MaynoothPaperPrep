"""Smoke tests for the Qt main window, run on the offscreen platform."""

import pytest
from PySide6.QtCore import QSettings, Qt

from scraper import default_allowed_years


@pytest.fixture
def main_window(qtbot, tmp_path, monkeypatch):
    """Build a MainWindow without touching the network or the real settings."""
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(
        QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings")
    )
    QSettings.setPath(
        QSettings.IniFormat, QSettings.SystemScope, str(tmp_path / "system-settings")
    )

    from ui import windows

    # Keep the window's settings in a temp ini file so the real plist cannot
    # leak values into the test (the app theme singleton still reads the real
    # one, which is harmless here).
    ini_path = str(tmp_path / "settings.ini")
    monkeypatch.setattr(
        windows, "QSettings", lambda *args: QSettings(ini_path, QSettings.IniFormat)
    )

    # The model list worker runs in a background thread; the smoke test must not
    # touch the network or leave a thread running.
    monkeypatch.setattr(windows.ModelListWorker, "start", lambda self: None)

    window = windows.MainWindow()
    qtbot.addWidget(window)
    yield window
    window.close()


def test_main_window_constructs(main_window):
    assert main_window.windowTitle() == "Maynooth Paper Scraper"
    assert main_window.tabs.count() == 4
    assert main_window.tabs.tabText(0) == "Login Info"
    assert "Topic Analysis" in [
        main_window.tabs.tabText(i) for i in range(main_window.tabs.count())
    ]
    assert main_window.module_list.count() == len(main_window.modules)
    assert main_window.module_list.count() > 0
    assert main_window.allowed_years_input.text() == ",".join(default_allowed_years())


def test_module_filter_hides_non_matching_rows(main_window):
    total = main_window.module_list.count()

    main_window.filter_modules("CS4")

    visible = [
        main_window.module_list.item(index)
        for index in range(total)
        if not main_window.module_list.item(index).isHidden()
    ]
    assert 0 < len(visible) < total
    for item in visible:
        code = str(item.data(Qt.UserRole)).lower()
        assert "cs4" in item.text().lower() or "cs4" in code
    assert main_window.module_count_label.text() == (
        f"{len(visible)} of {total} modules shown"
    )

    main_window.filter_modules("")
    assert main_window.module_count_label.text() == f"{total} of {total} modules shown"


def test_download_progress_updates_the_progress_bar(main_window):
    main_window.on_download_progress(2, 5)

    assert main_window.progress_bar.maximum() == 5
    assert main_window.progress_bar.value() == 2


def test_custom_module_selection_round_trip(main_window):
    main_window._add_custom_module_item("ZZ999", checked=True)

    assert "ZZ999" in main_window._selected_module_codes()

    main_window.clear_module_selection()

    assert main_window._selected_module_codes() == []
