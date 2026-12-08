"""Entry point for MaynoothPaperPrep."""

import argparse
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from platformdirs import user_log_dir

from ui import run_app

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
LOG_FILENAME = "maynooth_paper_prep.log"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5


def parse_args(argv=None):
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        prog="maynoothpaperprep",
        description="Scrape Maynooth past papers and generate study material.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="enable DEBUG level logging (default: INFO)",
    )
    return parser.parse_args(argv)


def configure_logging(debug=False):
    """Configure console + rotating file logging and return the log file path."""
    level = logging.DEBUG if debug else logging.INFO

    log_dir = Path(user_log_dir("MaynoothPaperPrep"))
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / LOG_FILENAME

    formatter = logging.Formatter(LOG_FORMAT)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    logging.basicConfig(
        level=level,
        format=LOG_FORMAT,
        handlers=[console_handler, file_handler],
        force=True,
    )
    return log_file


def main(argv=None):
    """Run the application."""
    args = parse_args(argv)
    log_file = configure_logging(args.debug)

    logger = logging.getLogger(__name__)
    logger.info("=" * 60)
    logger.info("Starting Maynooth Paper Prep Application")
    logger.debug("Log file: %s", log_file)
    logger.info("=" * 60)

    run_app()

    logger.info("Application shutdown complete")


if __name__ == "__main__":
    main()
