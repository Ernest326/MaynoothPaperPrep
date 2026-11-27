"""Tests for util/module_scraper.py."""

import json

import responses

from util import module_scraper

COURSES_URL = (
    "https://www.maynoothuniversity.ie/international/study-maynooth/available-courses"
)
CS_DEPARTMENT = COURSES_URL + "/computer-science"
MATHS_DEPARTMENT = COURSES_URL + "/mathematics"
RELATIVE_HISTORY = "/international/study-maynooth/available-courses/history"


@responses.activate
def test_fetch_departments_keeps_only_available_course_links(fixture_html):
    responses.add(
        responses.GET, COURSES_URL, body=fixture_html("departments_page.html")
    )

    links = module_scraper.fetch_departments()

    assert links == [CS_DEPARTMENT, MATHS_DEPARTMENT, RELATIVE_HISTORY]


@responses.activate
def test_fetch_modules_reads_the_table_and_sorts_by_code(fixture_html):
    responses.add(
        responses.GET, CS_DEPARTMENT, body=fixture_html("department_page.html")
    )

    modules = module_scraper.fetch_modules([CS_DEPARTMENT])

    assert modules == [
        {
            "name": "Computer Science 1",
            "index": "CS101",
            "semester": "1",
            "department": "Computer Science",
        },
        {
            "name": "Computer Science 2",
            "index": "CS201",
            "semester": "2",
            "department": "Computer Science",
        },
    ]


@responses.activate
def test_fetch_modules_skips_a_failing_department(fixture_html):
    responses.add(
        responses.GET, CS_DEPARTMENT, body=fixture_html("department_page.html")
    )
    responses.add(responses.GET, MATHS_DEPARTMENT, status=500, body="boom")

    modules = module_scraper.fetch_modules([MATHS_DEPARTMENT, CS_DEPARTMENT])

    assert [module["index"] for module in modules] == ["CS101", "CS201"]
    assert all(module["department"] == "Computer Science" for module in modules)


@responses.activate
def test_fetch_modules_resolves_relative_links(fixture_html):
    # fetch_departments returns hrefs exactly as written on the page. A
    # relative href must be resolved against the courses page before the
    # request, otherwise requests raises MissingSchema and the department is
    # silently dropped.
    resolved = "https://www.maynoothuniversity.ie" + RELATIVE_HISTORY
    responses.add(responses.GET, resolved, body=fixture_html("department_page.html"))

    modules = module_scraper.fetch_modules([RELATIVE_HISTORY])

    assert [module["index"] for module in modules] == ["CS101", "CS201"]


@responses.activate
def test_fetch_modules_handles_a_page_without_a_table():
    responses.add(
        responses.GET, MATHS_DEPARTMENT, body="<html><body>empty</body></html>"
    )

    assert module_scraper.fetch_modules([MATHS_DEPARTMENT]) == []


class FakePath:
    """Redirects run()'s output file into a temporary directory."""

    target_dir = None

    def __init__(self, *args, **kwargs):
        pass

    def resolve(self):
        return self

    @property
    def parent(self):
        return self.target_dir

    def __truediv__(self, other):
        return self.target_dir / other


@responses.activate
def test_run_writes_the_modules_json(fixture_html, tmp_path, monkeypatch):
    responses.add(
        responses.GET, COURSES_URL, body=fixture_html("departments_page.html")
    )
    responses.add(
        responses.GET, CS_DEPARTMENT, body=fixture_html("department_page.html")
    )
    responses.add(responses.GET, MATHS_DEPARTMENT, status=404, body="missing")

    FakePath.target_dir = tmp_path
    monkeypatch.setattr(module_scraper, "Path", FakePath)

    module_scraper.run()

    output_file = tmp_path / "modules.json"
    assert output_file.is_file()
    modules = json.loads(output_file.read_text(encoding="utf-8"))
    assert [module["index"] for module in modules] == ["CS101", "CS201"]
    assert modules[0]["name"] == "Computer Science 1"
