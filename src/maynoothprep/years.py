"""Parsing of exam-year selections such as '2020-2023' or '2021,2022'."""

import logging
import re

from .scraper import default_allowed_years

logger = logging.getLogger(__name__)


def split_year_tokens(text):
    """Split a year selection on commas and whitespace."""
    return [token for token in re.split(r"[,\s]+", (text or "").strip()) if token]


def expand_year_token(token):
    """Return the years named by one token ('2024' or '2020-2023').

    An empty list means the token was not recognised.
    """
    range_match = re.fullmatch(r"(\d{4})\s*[-–]\s*(\d{4})", token)
    if range_match:
        start, end = int(range_match.group(1)), int(range_match.group(2))
        if start > end:
            start, end = end, start
        return [str(year) for year in range(start, end + 1)]
    if token.isdigit() and len(token) == 4:
        return [token]
    return []


def parse_allowed_years(text):
    """
    Parse the 'Allowed Years' input into a list of year strings.

    Accepts comma/space separated years and ranges such as '2020-2026'.
    Unrecognised tokens are ignored. When nothing usable is supplied the
    scraper's default year window is used.

    Args:
        text (str): Raw text from the Allowed Years field.

    Returns:
        list[str]: De-duplicated year strings in input order.
    """
    years = []
    for token in split_year_tokens(text):
        years.extend(expand_year_token(token))

    if not years:
        logger.debug("No valid years supplied, falling back to default_allowed_years()")
        years = [str(year) for year in default_allowed_years()]

    return list(dict.fromkeys(years))
