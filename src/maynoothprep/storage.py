"""Module-catalogue persistence and output-path helpers."""

import json
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


def _project_root():
    """Return the directory that holds the ``util`` folder.

    That is the repository root in a source checkout, or the unpacked bundle
    directory in a PyInstaller build.
    """
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir:
        return Path(bundle_dir)
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT = _project_root()
# Module catalogue shipped with the application
MODULES_JSON = PROJECT_ROOT / "util" / "modules.json"


def load_modules(path=None):
    """
    Load the module catalogue, by default from util/modules.json.

    The catalogue is a list of dicts with the keys 'name', 'index' (the module
    code), 'semester' and 'department'. Older files use the misspelled key
    'deparment', so both are accepted.

    Args:
        path (str | Path | None): Catalogue file, or None for MODULES_JSON.

    Returns:
        list[dict]: Normalised entries with the keys code, name, department
        and semester, sorted by module code. An empty list is returned if the
        catalogue cannot be read.
    """
    path = MODULES_JSON if path is None else Path(path)
    try:
        with open(path, encoding="utf-8") as handle:
            raw_modules = json.load(handle)
    except (OSError, ValueError) as exc:
        logger.error(f"Could not load module catalogue from {path}: {exc}")
        return []

    if not isinstance(raw_modules, list):
        logger.error(f"Module catalogue {path} is not a list")
        return []

    modules = []
    for entry in raw_modules:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("index", "")).strip().upper()
        if not code:
            continue
        department = entry.get("department") or entry.get("deparment") or ""
        modules.append(
            {
                "code": code,
                "name": str(entry.get("name", "")).strip(),
                "department": str(department).strip(),
                "semester": str(entry.get("semester", "")).strip(),
            }
        )

    modules.sort(key=lambda module: module["code"])
    logger.info(f"Loaded {len(modules)} modules from {path}")
    return modules


def save_modules(modules, path=None):
    """Write raw catalogue entries as JSON, by default to util/modules.json.

    The data goes to a temporary file first, so an interrupted write cannot
    leave a truncated catalogue behind.

    Args:
        modules (list[dict]): Entries as produced by the module scraper.
        path (str | Path | None): Destination file, or None for MODULES_JSON.

    Returns:
        Path: The file that was written.
    """
    path = MODULES_JSON if path is None else Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(modules, handle, indent=4)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    logger.info(f"Wrote {len(modules)} modules to {path}")
    return path


def papers_dir(output_folder, module_code):
    """Return the folder holding a module's papers.

    ``module_code`` is used as a path component as given, so callers must
    sanitise it first.
    """
    return os.path.join(output_folder, module_code, "papers")


def paper_path(output_folder, module_code, filename):
    """Return the destination path of one paper.

    Both ``module_code`` and ``filename`` must already be sanitised.
    """
    return os.path.join(papers_dir(output_folder, module_code), filename)
