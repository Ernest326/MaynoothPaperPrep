"""Compatibility shim: the scraper now lives in ``maynoothprep.scraper``."""

# cloudscraper and time are re-exposed because callers patch them through here.
import time  # noqa: F401

import cloudscraper  # noqa: F401

from maynoothprep.scraper import *
