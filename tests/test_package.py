"""Tests for the maynoothprep package layout, storage and year parsing."""

import json
import subprocess
import sys

import pytest

import scraper as shim
from maynoothprep import scraper, storage, years


def test_scraper_is_importable_from_the_package():
    from maynoothprep.scraper import Scraper

    assert Scraper.__module__ == "maynoothprep.scraper"


@pytest.mark.parametrize(
    "name",
    [
        "Scraper",
        "default_allowed_years",
        "DEFAULT_ALLOWED_YEARS",
        "_clean_filename",
        "_looks_blocked",
        "_login_form_present",
        "_safe_module_code",
    ],
)
def test_shim_re_exports_the_public_api(name):
    assert getattr(shim, name) is getattr(scraper, name)


def test_every_exported_name_exists():
    assert all(hasattr(scraper, name) for name in scraper.__all__)


def test_core_package_does_not_import_qt():
    code = (
        "import sys\n"
        "import maynoothprep.cli, maynoothprep.scraper, maynoothprep.storage\n"
        "assert not [name for name in sys.modules if name.startswith('PySide6')]\n"
    )

    subprocess.run([sys.executable, "-c", code], check=True)


def test_shipped_catalogue_loads():
    assert storage.MODULES_JSON.is_file()
    assert storage.load_modules()


def test_load_modules_normalises_and_sorts(tmp_path):
    path = tmp_path / "modules.json"
    path.write_text(
        json.dumps(
            [
                {"index": "cs402", "name": " B ", "deparment": "Old Key"},
                {"index": "CS401", "name": "A", "department": "New", "semester": 1},
                {"index": "", "name": "no code"},
                "not a dict",
            ]
        ),
        encoding="utf-8",
    )

    assert storage.load_modules(path) == [
        {"code": "CS401", "name": "A", "department": "New", "semester": "1"},
        {"code": "CS402", "name": "B", "department": "Old Key", "semester": ""},
    ]


@pytest.mark.parametrize("content", [None, "not json", '{"index": "CS401"}'])
def test_load_modules_returns_an_empty_list_for_bad_files(tmp_path, content):
    path = tmp_path / "modules.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")

    assert storage.load_modules(path) == []


def test_save_modules_round_trips_without_leftovers(tmp_path):
    path = tmp_path / "nested" / "modules.json"

    written = storage.save_modules([{"index": "CS401", "name": "A"}], path)

    assert written == path
    assert storage.load_modules(path)[0]["code"] == "CS401"
    assert list(path.parent.iterdir()) == [path]


def test_save_modules_keeps_the_old_file_when_writing_fails(tmp_path):
    path = tmp_path / "modules.json"
    path.write_text("[]", encoding="utf-8")

    with pytest.raises(TypeError):
        storage.save_modules([{"index": object()}], path)

    assert path.read_text(encoding="utf-8") == "[]"
    assert list(tmp_path.iterdir()) == [path]


def test_output_path_helpers(tmp_path):
    root = str(tmp_path)

    assert storage.papers_dir(root, "CS401") == str(tmp_path / "CS401" / "papers")
    assert storage.paper_path(root, "CS401", "a.pdf") == str(
        tmp_path / "CS401" / "papers" / "a.pdf"
    )


def test_parse_allowed_years_is_exposed_by_the_package():
    assert years.parse_allowed_years("2023-2024") == ["2023", "2024"]
