"""Tests for the pure helpers and patterns in ui/windows.py."""

import pytest

from scraper import default_allowed_years
from ui.windows import MODULE_CODE_PATTERN, STUDENT_ID_PATTERN, parse_allowed_years


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2020-2023", ["2020", "2021", "2022", "2023"]),
        ("2021,2022 2023", ["2021", "2022", "2023"]),
        ("2021, 2021,2022", ["2021", "2022"]),
        ("2023-2021", ["2021", "2022", "2023"]),
        ("2020\u20132022", ["2020", "2021", "2022"]),
        ("2024, 2025-2026", ["2024", "2025", "2026"]),
        ("2019-2021,2020", ["2019", "2020", "2021"]),
    ],
)
def test_parse_allowed_years_accepts_lists_and_ranges(text, expected):
    assert parse_allowed_years(text) == expected


@pytest.mark.parametrize("text", ["", "   ", None, "abcd 123 20201", "20-21"])
def test_parse_allowed_years_falls_back_to_the_default_window(text):
    assert parse_allowed_years(text) == default_allowed_years()


def test_parse_allowed_years_ignores_three_digit_years():
    assert parse_allowed_years("2024 123") == ["2024"]


@pytest.mark.parametrize("student_id", ["12345678", "00000000"])
def test_student_id_pattern_accepts_eight_digits(student_id):
    assert STUDENT_ID_PATTERN.match(student_id)


@pytest.mark.parametrize("student_id", ["1234567", "123456789", "1234567a", ""])
def test_student_id_pattern_rejects_anything_else(student_id):
    assert STUDENT_ID_PATTERN.match(student_id) is None


@pytest.mark.parametrize("code", ["CS101", "MA201", "PH301A", "BI110"])
def test_module_code_pattern_accepts_maynooth_codes(code):
    assert MODULE_CODE_PATTERN.match(code)


@pytest.mark.parametrize(
    "code", ["cs101", "C101", "CS1010", "CS 101", "CS101-", "../CS101", ""]
)
def test_module_code_pattern_rejects_malformed_codes(code):
    assert MODULE_CODE_PATTERN.match(code) is None
