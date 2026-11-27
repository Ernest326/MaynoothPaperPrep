"""Compatibility shim: the scraper now lives in ``maynoothprep.scraper``.

Existing callers do ``import scraper`` and reach for both public and private
helpers. Rather than copying names, this module replaces itself in
``sys.modules`` with the implementation module. That keeps ``import scraper``
working while making module-level monkeypatching (``scraper.LOGIN_ATTEMPTS``,
``scraper.time``, ``scraper.cloudscraper``) reach the real code.
"""

import sys

from maynoothprep import scraper as _impl

sys.modules[__name__] = _impl
