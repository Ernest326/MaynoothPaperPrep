"""
Maynooth Paper Prep UI Module - Main Window Implementation
=========================================================

This file implements the main application window for the Maynooth Paper Prep application.
It provides a complete PySide6-based user interface with:
- User authentication form
- Module selection
- Output directory selection
- AI processing options
- Themeable interface (light/dark modes)
- Multithreaded background operations

The UI is designed to be responsive and user-friendly, preventing any freezing
during long-running operations by offloading work to background threads.
"""

# Standard library imports
import json
import logging
import os
import re
import sys
from html import escape as html_escape
from pathlib import Path

logger = logging.getLogger(__name__)

# Third-party imports
import requests
from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtGui import QColor, QTextCursor

# PySide6 imports for UI components
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# keyring stores secrets in the OS keychain; degrade gracefully if unavailable
try:
    import keyring
except ImportError:  # pragma: no cover - depends on the host environment
    keyring = None

import ai
import analysis
import scraper
from scraper import default_allowed_years

from .styles import build_palette, theme, tokens_for

# ==========================================================================
# Application-wide constants
# ==========================================================================
SETTINGS_ORGANISATION = "MaynoothPaperPrep"
SETTINGS_APPLICATION = "MaynoothPaperPrep"
KEYRING_SERVICE = "MaynoothPaperPrep"
KEYRING_PASSWORD_ACCOUNT = "maynooth_password"
KEYRING_API_KEY_ACCOUNT = "openrouter_api_key"

OPENROUTER_BASE_URL = ai.OPENROUTER_BASE_URL

# Module catalogue shipped with the application
MODULES_JSON = Path(__file__).resolve().parent.parent / "util" / "modules.json"

# Maynooth module codes, e.g. CS101, MA201, PH301A
MODULE_CODE_PATTERN = re.compile(r"^[A-Z]{2,3}\d{3}[A-Z]?$")
# Student IDs are eight digits
STUDENT_ID_PATTERN = re.compile(r"^\d{8}$")


# ==========================================================================
# Helper functions
# ==========================================================================
def load_modules():
    """
    Load the module catalogue from util/modules.json.

    The catalogue is a list of dicts with the keys 'name', 'index' (the module
    code), 'semester' and 'department'. Older files use the misspelled key
    'deparment', so both are accepted.

    Returns:
        list[dict]: Normalised entries with the keys code, name, department
        and semester, sorted by module code. An empty list is returned if the
        catalogue cannot be read.
    """
    try:
        with open(MODULES_JSON, encoding="utf-8") as handle:
            raw_modules = json.load(handle)
    except (OSError, ValueError) as exc:
        logger.error(f"Could not load module catalogue from {MODULES_JSON}: {exc}")
        return []

    if not isinstance(raw_modules, list):
        logger.error(f"Module catalogue {MODULES_JSON} is not a list")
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
    logger.info(f"Loaded {len(modules)} modules from {MODULES_JSON}")
    return modules


def format_module_label(module):
    """
    Build the display label for a catalogue module.

    Args:
        module (dict): A normalised module entry from load_modules().

    Returns:
        str: A single-line label showing code, name, department and semester.
    """
    parts = [module["code"]]
    if module["name"]:
        parts.append(module["name"])
    if module["department"]:
        parts.append(module["department"])
    if module["semester"]:
        parts.append(f"Semester {module['semester']}")
    return " — ".join(parts)


def parse_allowed_years(text):
    """
    Parse the 'Allowed Years' input into a list of year strings.

    Accepts comma/space separated years and ranges such as '2020-2026'.
    When nothing usable is supplied the scraper's default year window is used.

    Args:
        text (str): Raw text from the Allowed Years field.

    Returns:
        list[str]: De-duplicated year strings in input order.
    """
    years = []
    for token in re.split(r"[,\s]+", (text or "").strip()):
        if not token:
            continue
        range_match = re.fullmatch(r"(\d{4})\s*[-–]\s*(\d{4})", token)
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            if start > end:
                start, end = end, start
            years.extend(str(year) for year in range(start, end + 1))
        elif token.isdigit() and len(token) == 4:
            years.append(token)

    if not years:
        logger.debug("No valid years supplied, falling back to default_allowed_years()")
        years = [str(year) for year in default_allowed_years()]

    return list(dict.fromkeys(years))


def _keyring_get(account):
    """Read a secret from the OS keychain, returning None when unavailable."""
    if keyring is None:
        logger.debug("keyring is not installed; no stored secret available")
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, account)
    except Exception as exc:  # keyring backends can fail in many ways
        logger.warning(f"Could not read {account} from the keychain: {exc}")
        return None


def _keyring_set(account, secret):
    """Store a secret in the OS keychain. Never writes secrets to disk in plain text."""
    if keyring is None:
        logger.warning("keyring is not installed; secret was not stored")
        return False
    try:
        keyring.set_password(KEYRING_SERVICE, account, secret)
        logger.debug(f"Stored secret for {account} in the keychain")
        return True
    except Exception as exc:
        logger.warning(f"Could not store {account} in the keychain: {exc}")
        return False


def _keyring_delete(account):
    """Remove a secret from the OS keychain, ignoring missing entries."""
    if keyring is None:
        return
    try:
        keyring.delete_password(KEYRING_SERVICE, account)
        logger.debug(f"Deleted keychain entry for {account}")
    except Exception as exc:
        logger.debug(f"No keychain entry deleted for {account}: {exc}")


class ScraperWorker(QThread):
    """
    Worker thread to run the scraper without blocking the UI.

    This class extends QThread to perform paper scraping operations in a background
    thread, keeping the UI responsive during potentially long-running operations.
    It communicates with the main thread using Qt's signal-slot mechanism.

    Signals:
        finished(bool, str): Emitted when scraping completes, with success status and message.
            A cancelled run reports False and scraper.CANCELLED_RESULT.
        progress(int, int): Emitted to update progress, with current and total values.
    """

    # Signal that will be emitted when the scraping is complete
    # - bool: Whether the scraping was successful
    # - str: Success message or error message
    finished = Signal(bool, str)
    progress = Signal(int, int)  # current, total

    def __init__(
        self,
        username,
        password,
        module_code,
        output_folder,
        allowed_years=None,
        scraper_instance=None,
    ):
        """
        Initialize the worker thread with the necessary scraping parameters.

        Args:
            username (str): The student ID for Maynooth authentication
            password (str): The password for Maynooth authentication
            module_code (str): The module code to scrape papers for
            output_folder (str): The directory where scraped papers will be saved
            allowed_years (list[str] | None): Years to download, or None for defaults
            scraper_instance (scraper.Scraper | None): Session shared by a module
                queue. When given, its own allowed years apply; otherwise a new
                Scraper is created from allowed_years.
        """
        # Initialize the parent QThread
        super().__init__()
        logger.debug(f"Initializing ScraperWorker for module: {module_code}")
        self.username = username
        self.password = password
        self.module_code = module_code
        self.output_folder = output_folder
        if scraper_instance is None:
            scraper_instance = scraper.Scraper(allowed_years=allowed_years)
        self.scraper = scraper_instance
        self.progress_callback = None
        logger.debug(f"ScraperWorker initialized - output folder: {output_folder}")

    def cancel(self):
        """Ask the scraper to stop. The finished signal is still emitted."""
        logger.info(f"Cancelling ScraperWorker for module: {self.module_code}")
        self.scraper.cancel()

    def run(self):
        """
        Execute the scraping operation in the background thread.

        This method is automatically called when the thread's start() method is called.
        It runs the scraper with the provided authentication and module information,
        then emits the finished signal with the result.
        """
        logger.info(f"ScraperWorker thread started for module: {self.module_code}")

        # Define a progress callback to emit progress updates
        def progress_cb(current, total):
            logger.debug(f"ScraperWorker progress update: {current}/{total}")
            self.progress.emit(current, total)

        # Assign the progress callback to the scraper
        self.scraper.progress_callback = progress_cb

        # Run the scraper and get the result
        # The scraper.start method returns True on success or a failure message
        logger.info(f"Starting scraper for module: {self.module_code.upper()}")
        try:
            result = self.scraper.start(
                self.username,
                self.password,
                self.module_code.upper(),
                self.output_folder,
            )
        except Exception as exc:  # the queue stalls if finished is never emitted
            logger.exception(f"Scraper raised for module {self.module_code}")
            result = f"Error: Unexpected error ({exc})"

        # Signal the result back to the main thread
        if result is True:
            # Success case: emit True with a success message
            logger.info(
                f"ScraperWorker completed successfully for module: {self.module_code}"
            )
            self.finished.emit(True, "Success")
        elif result == scraper.CANCELLED_RESULT:
            logger.info(f"ScraperWorker cancelled for module: {self.module_code}")
            self.finished.emit(False, result)
        else:
            # Failure/partial case: emit False with the scraper's message
            logger.error(
                f"ScraperWorker failed for module {self.module_code}: {result}"
            )
            self.finished.emit(False, str(result))


class OpenRouterWorker(QThread):
    """
    Worker thread that streams a chat completion from OpenRouter.

    The full conversation history is sent on every turn so the model keeps
    context. Tokens are emitted as they arrive so the UI can render them
    incrementally.

    Signals:
        chunk(str): A piece of the response as it is received.
        completed(str): The complete response text once streaming ends.
        error(str): A failure message.
    """

    chunk = Signal(str)
    completed = Signal(str)
    error = Signal(str)

    def __init__(self, messages, model, api_key, settings, parent=None):
        """
        Initialize the worker.

        Args:
            messages (list[dict]): Full conversation history (role/content dicts).
            model (str): OpenRouter model identifier.
            api_key (str): OpenRouter API key.
            settings (dict): Model settings with 'temperature' and 'max_tokens'.
            parent (QObject | None): Optional Qt parent.
        """
        super().__init__(parent)
        self.messages = messages
        self.model = model
        self.api_key = api_key
        self.settings = settings
        logger.debug(
            f"OpenRouterWorker initialised - model={model}, "
            f"messages={len(messages)}, temperature={settings.get('temperature')}, "
            f"max_tokens={settings.get('max_tokens')}"
        )

    def run(self):
        """Stream a completion from OpenRouter and emit the result."""
        try:
            from openai import OpenAI
        except ImportError:
            logger.error("The 'openai' package is not installed")
            self.error.emit(
                "The 'openai' package is required for OpenRouter support. "
                "Install it with 'uv sync'."
            )
            return

        logger.info(f"Sending request to OpenRouter for model: {self.model}")
        try:
            client = OpenAI(base_url=OPENROUTER_BASE_URL, api_key=self.api_key)
            stream = client.chat.completions.create(
                model=self.model,
                messages=self.messages,
                temperature=float(self.settings.get("temperature", 1.0)),
                max_tokens=int(self.settings.get("max_tokens", 512)),
                stream=True,
            )

            pieces = []
            for event in stream:
                choices = getattr(event, "choices", None)
                if not choices:
                    continue
                piece = getattr(choices[0].delta, "content", None)
                if piece:
                    pieces.append(piece)
                    self.chunk.emit(piece)

            response = "".join(pieces)
            logger.info(f"OpenRouter response complete: {len(response)} characters")
            self.completed.emit(response)
        except Exception as exc:
            logger.error(f"OpenRouter request failed: {exc}")
            logger.exception("Full exception details:")
            self.error.emit(f"OpenRouter error: {exc}")


class ModelListWorker(QThread):
    """
    Worker thread that fetches the available model list from OpenRouter.

    Signals:
        models_loaded(list): Model identifiers, or an empty list on failure.
    """

    models_loaded = Signal(list)

    def run(self):
        """Fetch /models from OpenRouter and emit the identifiers."""
        url = f"{OPENROUTER_BASE_URL}/models"
        logger.info(f"Fetching OpenRouter model list from {url}")
        try:
            response = requests.get(url, timeout=20)
            response.raise_for_status()
            payload = response.json().get("data", [])
            model_ids = sorted(
                {
                    str(entry.get("id"))
                    for entry in payload
                    if isinstance(entry, dict) and entry.get("id")
                },
                key=str,
            )
            logger.info(f"Loaded {len(model_ids)} models from OpenRouter")
            self.models_loaded.emit(model_ids)
        except Exception as exc:
            logger.error(f"Could not load OpenRouter model list: {exc}")
            self.models_loaded.emit([])


class ExtractTextWorker(QThread):
    """
    Worker thread that extracts the text of a PDF, including any OCR.

    Signals:
        completed(str, str): The file path and its extracted text.
        error(str): A failure message.
    """

    completed = Signal(str, str)
    error = Signal(str)

    def __init__(self, pdf_path, parent=None):
        super().__init__(parent)
        self.pdf_path = pdf_path

    def run(self):
        """Extract the text and emit the result."""
        try:
            text = ai.extract_text(self.pdf_path)
        except Exception as exc:
            logger.error(f"Text extraction failed for {self.pdf_path}: {exc}")
            self.error.emit(str(exc))
            return
        self.completed.emit(str(self.pdf_path), text)


class StudyMaterialWorker(QThread):
    """
    Worker thread that generates study material for one module folder.

    Signals:
        completed(str): Path of the Markdown file that was written.
        error(str): A failure message.
    """

    completed = Signal(str)
    error = Signal(str)

    def __init__(self, module_dir, api_key, model, parent=None):
        super().__init__(parent)
        self.module_dir = module_dir
        self.api_key = api_key
        self.model = model

    def run(self):
        """Generate the study material and emit the output path."""
        try:
            output_path = ai.generate_study_material(
                self.module_dir, self.api_key, self.model
            )
        except Exception as exc:
            logger.error(f"Study material generation failed: {exc}")
            logger.debug("Full exception details:", exc_info=True)
            self.error.emit(str(exc))
            return
        self.completed.emit(str(output_path))


class ModelSettingsDialog(QDialog):
    """
    Dialog for configuring model parameters such as temperature and max tokens.
    Used for OpenRouter models.
    """

    def __init__(self, parent=None, settings=None):
        """
        Initialize the dialog, pre-filling it with the current settings.

        Args:
            parent (QWidget | None): Optional Qt parent.
            settings (dict | None): Current settings with 'temperature' and
                'max_tokens'; defaults are used when omitted.
        """
        super().__init__(parent)
        current = settings or {}
        logger.debug(f"Opening ModelSettingsDialog with current settings: {current}")

        self.setWindowTitle("Model Settings")
        layout = QFormLayout(self)

        self.temperature_input = QDoubleSpinBox()
        self.temperature_input.setRange(0.0, 2.0)
        self.temperature_input.setSingleStep(0.1)
        self.temperature_input.setDecimals(1)
        self.temperature_input.setValue(float(current.get("temperature", 1.0)))

        self.max_tokens_input = QSpinBox()
        self.max_tokens_input.setRange(1, 32768)
        self.max_tokens_input.setSingleStep(64)
        self.max_tokens_input.setValue(int(current.get("max_tokens", 512)))

        layout.addRow("Temperature", self.temperature_input)
        layout.addRow("Max Tokens", self.max_tokens_input)
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def get_settings(self):
        """Return the configured model settings."""
        return {
            "temperature": float(self.temperature_input.value()),
            "max_tokens": int(self.max_tokens_input.value()),
        }


class MarkdownTextEdit(QTextEdit):
    """
    QTextEdit subclass that renders markdown as HTML for chat display.
    Used in the AI Generation tab for rich chat formatting.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setAcceptRichText(True)

    def append_markdown(self, markdown_text):
        """Render markdown and append it to the view."""
        try:
            import markdown

            html = markdown.markdown(
                markdown_text, extensions=["fenced_code", "tables"]
            )
        except ImportError:
            html = markdown_text
        self.append_html(html + "<br>")

    def append_html(self, html_text):
        """Append already-rendered HTML to the view."""
        self.moveCursor(QTextCursor.End)
        self.insertHtml(html_text)
        self.moveCursor(QTextCursor.End)

    def append_plain(self, text):
        """Append raw text (escaping handled by the caller) to the view."""
        self.moveCursor(QTextCursor.End)
        self.insertPlainText(text)
        self.moveCursor(QTextCursor.End)


class AnalysisCancelled(Exception):
    """Raised inside the analysis thread when the window is closing."""


class AnalysisWorker(QThread):
    """
    Worker thread that runs the topic analysis for one module.

    Signals:
        completed(object): The analysis.TopicReport.
        failed(str): A failure message.
    """

    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, module_dir, extract_text=None, tagger=None, parent=None):
        """
        Args:
            module_dir (Path): Module directory containing a 'papers' folder.
            extract_text (callable | None): Passed to analysis.analyse_module.
            tagger (callable | None): Question tagger, None for keyword matching.
            parent (QObject | None): Optional Qt parent.
        """
        super().__init__(parent)
        self.module_dir = module_dir
        self.extract_text = extract_text
        self.tagger = tagger

    def _tag(self, question):
        """Tag one question, stopping early if interruption was requested."""
        if self.isInterruptionRequested():
            raise AnalysisCancelled()
        return (self.tagger or analysis.keyword_tagger)(question)

    def run(self):
        """Run the analysis and emit the report."""
        logger.info(f"Analysing topics in {self.module_dir}")
        try:
            report = analysis.analyse_module(
                self.module_dir, self.extract_text, tagger=self._tag
            )
            fallbacks = getattr(self.tagger, "fallback_count", 0)
            if fallbacks:
                report.notes.append(
                    f"LLM tagging failed for {fallbacks} of {report.questions} "
                    "questions; keyword matching was used for those."
                )
        except AnalysisCancelled:
            logger.info("Topic analysis cancelled")
        except ImportError as exc:
            logger.error(f"Topic analysis is missing a component: {exc}")
            self.failed.emit(f"PDF text extraction is unavailable: {exc}")
        except Exception as exc:
            logger.exception("Topic analysis failed")
            self.failed.emit(str(exc))
        else:
            self.completed.emit(report)


class TopicAnalysisTab(QWidget):
    """
    Tab showing which topics recur across the years of a module's papers.

    Modules are the folders inside the output directory that have a 'papers'
    folder, which is the layout the scraper writes.
    """

    def __init__(self, get_output_folder, get_llm_config, parent=None):
        """
        Args:
            get_output_folder (callable): Returns the current output directory.
            get_llm_config (callable): Returns (api_key, model) for OpenRouter.
            parent (QWidget | None): Optional Qt parent.
        """
        super().__init__(parent)
        self.get_output_folder = get_output_folder
        self.get_llm_config = get_llm_config
        self.extract_text = None  # None means ai.extract_text
        self.report = None
        self.worker = None

        layout = QVBoxLayout(self)

        picker_layout = QHBoxLayout()
        module_label = QLabel("Module:")
        module_label.setObjectName("fieldLabel")
        self.module_select = QComboBox()
        self.module_select.setMinimumWidth(200)
        self.refresh_button = QPushButton("Refresh Modules")
        self.refresh_button.clicked.connect(self.refresh_modules)
        self.analyse_button = QPushButton("Analyse")
        self.analyse_button.clicked.connect(self.start_analysis)
        picker_layout.addWidget(module_label)
        picker_layout.addWidget(self.module_select, 1)
        picker_layout.addWidget(self.refresh_button)
        picker_layout.addWidget(self.analyse_button)
        layout.addLayout(picker_layout)

        self.llm_check = QCheckBox(
            "Tag with an LLM (sends question text to OpenRouter)"
        )
        self.llm_check.setToolTip(
            "Uses the API key and model from the AI Generation tab. "
            "Without this, topics are matched by keyword on your computer."
        )
        layout.addWidget(self.llm_check)

        self.table = QTableWidget()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table)

        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        # Messages include filenames and error text, which are not markup
        self.summary_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.summary_label)

        export_layout = QHBoxLayout()
        export_layout.addStretch()
        self.export_button = QPushButton("Export Markdown")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_markdown)
        export_layout.addWidget(self.export_button)
        layout.addLayout(export_layout)

        self.refresh_modules()

    def showEvent(self, event):
        """Pick up newly downloaded modules whenever the tab is opened."""
        self.refresh_modules()
        super().showEvent(event)

    def apply_theme(self, theme_name):
        """Style the table, which the application stylesheets do not cover."""
        t = tokens_for(theme_name)
        self.table.setStyleSheet(
            f"QTableWidget {{ background: {t['surface']}; "
            f"border: 1px solid {t['border']}; gridline-color: {t['border']}; "
            f"color: {t['text']}; }}"
            f"QHeaderView::section {{ background: {t['surface_alt']}; "
            f"border: 1px solid {t['border']}; padding: 4px; "
            f"color: {t['text']}; }}"
            f"QTableWidget::indicator:unchecked {{ border: 1px solid {t['border']}; "
            f"background: {t['input_bg']}; }}"
            f"QTableWidget::indicator:checked {{ border: 1px solid {t['accent']}; "
            f"background: {t['accent']}; }}"
        )

    def refresh_modules(self):
        """List the modules that have a 'papers' folder in the output directory."""
        folder = Path(self.get_output_folder())
        try:
            module_dirs = sorted(
                path for path in folder.iterdir() if (path / "papers").is_dir()
            )
        except OSError as exc:
            logger.debug(f"Could not list modules in {folder}: {exc}")
            module_dirs = []

        selected = self.module_select.currentText()
        self.module_select.clear()
        for path in module_dirs:
            self.module_select.addItem(path.name, str(path))
        index = self.module_select.findText(selected)
        if index >= 0:
            self.module_select.setCurrentIndex(index)

        if not self._is_running():
            self.analyse_button.setEnabled(bool(module_dirs))
            if not module_dirs:
                self.summary_label.setText(
                    f"No downloaded modules found in {folder}. "
                    "Download papers first."
                )
            elif self.report is None:
                self.summary_label.setText("Select a module and press Analyse.")

    def _is_running(self):
        return self.worker is not None and self.worker.isRunning()

    def start_analysis(self):
        """Analyse the selected module in a background thread."""
        module_dir = self.module_select.currentData()
        if self._is_running() or not module_dir:
            return

        tagger = None
        if self.llm_check.isChecked():
            api_key, model = self.get_llm_config()
            if not api_key:
                QMessageBox.warning(
                    self,
                    "API key required",
                    "Enter your OpenRouter API key in the AI Generation tab, "
                    "or untick LLM tagging.",
                )
                return
            try:
                tagger = analysis.make_llm_tagger(api_key, model)
            except Exception as exc:
                logger.error(f"Could not create the OpenRouter client: {exc}")
                QMessageBox.warning(self, "LLM tagging unavailable", str(exc))
                return

        self.report = None
        self.table.clear()
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self.analyse_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.summary_label.setText("Analysing papers...")

        self.worker = AnalysisWorker(
            Path(module_dir), self.extract_text, tagger, parent=self
        )
        self.worker.completed.connect(self.show_report)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

    def show_report(self, report):
        """
        Render a report as a topic-by-year heatmap table.

        Args:
            report (analysis.TopicReport): The report to display.
        """
        self.report = report
        headers = ["Topic", "Years seen", "Questions"]
        headers.extend(str(year) for year in report.years)
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(report.topics))

        peak = max(
            (count for t in report.topics for count in t["year_counts"].values()),
            default=1,
        )
        for row, topic in enumerate(report.topics):
            values = [
                topic["name"],
                f"{len(topic['years'])} of {len(report.years)}",
                str(topic["count"]),
            ]
            values.extend(
                str(topic["year_counts"].get(year, "")) for year in report.years
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column:
                    item.setTextAlignment(Qt.AlignCenter)
                if column >= 3 and value:
                    # Translucent blue reads on both the light and dark themes
                    alpha = 50 + round(180 * int(value) / peak)
                    item.setBackground(QColor(52, 152, 219, alpha))
                self.table.setItem(row, column, item)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Stretch)

        lines = [report.summary(), *report.notes]
        if report.skipped:
            lines.append("Skipped: " + "; ".join(report.skipped[:3]))
            if len(report.skipped) > 3:
                lines.append("The Markdown export lists every skipped paper.")
        self.summary_label.setText("\n".join(lines))
        self.export_button.setEnabled(True)

    def _on_failed(self, message):
        """Show why the analysis failed."""
        self.summary_label.setText(f"Analysis failed: {message}")

    def _on_worker_finished(self):
        """Allow another run once the thread has stopped."""
        self.analyse_button.setEnabled(self.module_select.count() > 0)

    def export_markdown(self):
        """Save the current report to a Markdown file chosen by the user."""
        if self.report is None:
            return
        default = Path(self.get_output_folder()) / f"{self.report.module}-topics.md"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export Markdown", str(default.absolute()), "Markdown (*.md)"
        )
        if not file_path:
            return
        try:
            Path(file_path).write_text(self.report.to_markdown(), encoding="utf-8")
        except OSError as exc:
            logger.error(f"Could not export the report to {file_path}: {exc}")
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        logger.info(f"Exported topic report to {file_path}")
        self.summary_label.setText(f"Exported to {file_path}")

    def shutdown(self):
        """Stop a running analysis so the thread is not destroyed mid-run."""
        if self._is_running():
            self.worker.requestInterruption()
            self.worker.wait()


class MainWindow(QMainWindow):
    """
    Main application window for the Maynooth Paper Prep application.

    This class provides the complete user interface for the application,
    including all form inputs, buttons, and status information. It handles
    user interactions, validates inputs, and manages the background scraping
    process through the ScraperWorker thread.
    """

    def __init__(self):
        """
        Initialize the main window with default settings and UI setup.

        This constructor:
        1. Calls the parent QMainWindow constructor
        2. Sets up window properties (title, size, etc.)
        3. Initializes application variables
        4. Sets up the user interface
        5. Restores persisted settings
        6. Applies the current theme
        """
        # Initialize the parent QMainWindow
        super().__init__()
        logger.info("Initializing MainWindow")

        # Window settings
        self.setWindowTitle("Maynooth Paper Scraper")
        self.setGeometry(100, 100, 820, 640)
        logger.debug("Window geometry set to 100, 100, 820, 640")

        # Persistent settings (theme lives in ui/styles.py)
        self.settings = QSettings(SETTINGS_ORGANISATION, SETTINGS_APPLICATION)

        # Application variables
        self.output_folder = "./papers"  # Default output folder
        logger.debug(f"Default output folder: {self.output_folder}")

        self.modules = load_modules()
        self._model_settings = {"temperature": 1.0, "max_tokens": 512}
        self.messages = []  # OpenRouter conversation history
        self._preferred_model = ""
        self._modules_to_scrape = []
        self._current_scrape_index = 0
        self._scrape_results = []
        # Shared by every module in the running queue; None when idle.
        self._queue_scraper = None
        # Browser-backed fetcher. Cloudflare blocks plain requests, so page
        # fetches and login go through a hidden Chromium session.
        self._browser_session = None
        self._queue_login = ("", "")
        self._queue_output_folder = ""
        self._cancel_requested = False
        self._restoring = False
        self._ui_ready = False
        self.worker = None
        self.chat_worker = None
        self.model_worker = None
        self.file_worker = None
        self.study_worker = None
        # Files extracted while a reply was streaming, added once it ends
        self._pending_files = []

        # Set up the UI components
        logger.info("Setting up UI components")
        self.setup_ui()
        self._ui_ready = True
        logger.info("Restoring persisted settings")
        self.restore_settings()
        # The topic tab scanned the default output folder during setup_ui;
        # rescan now that the saved output folder is restored.
        self.topic_tab.refresh_modules()
        logger.info("Applying initial theme")
        self.apply_theme()
        logger.info("Loading OpenRouter model list")
        self.load_openrouter_models()
        logger.info("MainWindow initialization complete")

    def setup_ui(self):
        """
        Set up the main UI, including tabbed layout, all widgets, and signal connections.
        Tabs: Login Info, Downloads/Module Selection, AI Generation,
        Topic Analysis.
        """
        # ======================================================================
        # Main widget and layout
        # ======================================================================
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(20, 20, 20, 20)
        main_layout.setSpacing(15)

        # Header section with title and theme toggle
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 10)
        title_label = QLabel("Maynooth Paper Scraper")
        title_label.setObjectName("titleLabel")
        self.theme_button = QPushButton("Toggle Theme")
        self.theme_button.setObjectName("themeButton")
        self.theme_button.setToolTip("Toggle Dark/Light Theme")
        self.theme_button.clicked.connect(self.toggle_theme)
        header_layout.addWidget(title_label)
        header_layout.addStretch()
        header_layout.addWidget(self.theme_button)
        main_layout.addLayout(header_layout)

        # ======================================================================
        # Tab Widget
        # ======================================================================
        self.tabs = QTabWidget()
        main_layout.addWidget(self.tabs)

        # ------------------- Login Info Tab -------------------
        self.login_tab = QWidget()
        login_tab_layout = QVBoxLayout(self.login_tab)
        login_group = QGroupBox("Login Information")
        login_layout = QGridLayout()
        login_group.setLayout(login_layout)
        username_label = QLabel("Username:")
        username_label.setObjectName("fieldLabel")
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Student ID (e.g. 12345678)")
        login_layout.addWidget(username_label, 0, 0)
        login_layout.addWidget(self.username_input, 0, 1)
        password_label = QLabel("Password:")
        password_label.setObjectName("fieldLabel")
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setPlaceholderText("Your Maynooth account password")
        login_layout.addWidget(password_label, 1, 0)
        login_layout.addWidget(self.password_input, 1, 1)
        self.remember_password_check = QCheckBox(
            "Remember password (stored in OS keychain)"
        )
        self.remember_password_check.setToolTip(
            "Stores the Maynooth password and OpenRouter API key in your "
            "system keychain, never in a plain-text file."
        )
        login_layout.addWidget(self.remember_password_check, 2, 0, 1, 2)
        login_tab_layout.addWidget(login_group)
        login_tab_layout.addStretch()
        self.tabs.addTab(self.login_tab, "Login Info")

        # ------------------- Downloads/Module Selection Tab -------------------
        self.downloads_tab = QWidget()
        downloads_tab_layout = QVBoxLayout(self.downloads_tab)

        # Module Listing group
        module_group = QGroupBox("Module Selection")
        module_layout = QVBoxLayout()
        module_group.setLayout(module_layout)

        # Filter row
        filter_layout = QHBoxLayout()
        self.module_filter_input = QLineEdit()
        self.module_filter_input.setPlaceholderText(
            "Filter modules by code, name or department..."
        )
        self.module_filter_input.setClearButtonEnabled(True)
        self.select_all_btn = QPushButton("Select All Shown")
        self.clear_selection_btn = QPushButton("Clear Selection")
        filter_layout.addWidget(self.module_filter_input)
        filter_layout.addWidget(self.select_all_btn)
        filter_layout.addWidget(self.clear_selection_btn)
        module_layout.addLayout(filter_layout)

        # Catalogue list (checkable)
        self.module_list = QListWidget()
        self.module_list.setAlternatingRowColors(True)
        self.module_list.setUniformItemSizes(True)
        self.module_list.setMinimumHeight(220)
        self.module_count_label = QLabel()
        self.module_count_label.setObjectName("fieldLabel")
        for module in self.modules:
            item = QListWidgetItem(format_module_label(module))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            item.setData(Qt.UserRole, module["code"])
            item.setToolTip(
                f"{module['code']} — {module['name']}\n"
                f"{module['department']} (Semester {module['semester']})"
            )
            self.module_list.addItem(item)
        module_layout.addWidget(self.module_list)
        module_layout.addWidget(self.module_count_label)

        # Custom module add/remove controls
        custom_layout = QHBoxLayout()
        self.custom_module_input = QLineEdit()
        self.custom_module_input.setPlaceholderText(
            "Add custom module code (e.g. CS101)..."
        )
        self.add_custom_btn = QPushButton("Add")
        self.remove_custom_btn = QPushButton("Remove Selected")
        custom_layout.addWidget(self.custom_module_input)
        custom_layout.addWidget(self.add_custom_btn)
        custom_layout.addWidget(self.remove_custom_btn)
        module_layout.addLayout(custom_layout)

        # Custom modules get their own list so they never touch the catalogue
        self.custom_module_list = QListWidget()
        self.custom_module_list.setMaximumHeight(90)
        self.custom_module_list.setToolTip(
            "Custom module codes (checked ones are scraped)"
        )
        module_layout.addWidget(self.custom_module_list)

        # Autocomplete for the custom module input
        self.module_completer = QCompleter(
            [module["code"] for module in self.modules], self
        )
        self.module_completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.module_completer.setFilterMode(Qt.MatchContains)
        self.module_completer.setCompletionMode(QCompleter.PopupCompletion)
        self.custom_module_input.setCompleter(self.module_completer)

        self.add_custom_btn.clicked.connect(self.add_custom_module)
        self.remove_custom_btn.clicked.connect(self.remove_selected_custom_modules)
        self.module_filter_input.textChanged.connect(self.filter_modules)
        self.select_all_btn.clicked.connect(self.select_all_shown_modules)
        self.clear_selection_btn.clicked.connect(self.clear_module_selection)
        downloads_tab_layout.addWidget(module_group)

        # Paper Info group
        paper_group = QGroupBox("Paper Information")
        paper_layout = QGridLayout()
        paper_group.setLayout(paper_layout)
        output_label = QLabel("Output Directory:")
        output_label.setObjectName("fieldLabel")
        output_layout = QHBoxLayout()
        self.output_display = QLineEdit(self.output_folder)
        self.output_display.setReadOnly(True)
        output_btn = QPushButton("Browse...")
        output_btn.setObjectName("browseButton")
        output_btn.clicked.connect(self.select_output_folder)
        output_layout.addWidget(self.output_display)
        output_layout.addWidget(output_btn)
        paper_layout.addWidget(output_label, 0, 0)
        paper_layout.addLayout(output_layout, 0, 1)

        # Allowed Years input
        allowed_years_label = QLabel("Allowed Years:")
        allowed_years_label.setObjectName("fieldLabel")
        self.allowed_years_input = QLineEdit()
        self.allowed_years_input.setPlaceholderText("e.g. 2020-2026 or 2021,2022,2023")
        self.allowed_years_input.setText(
            ",".join(str(year) for year in default_allowed_years())
        )
        paper_layout.addWidget(allowed_years_label, 1, 0)
        paper_layout.addWidget(self.allowed_years_input, 1, 1)

        downloads_tab_layout.addWidget(paper_group)
        # Progress Bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        downloads_tab_layout.addWidget(self.progress_bar)
        # Start and Cancel buttons
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.start_button = QPushButton("Start")
        self.start_button.setObjectName("startButton")
        self.start_button.clicked.connect(self.start_scraper)
        button_layout.addWidget(self.start_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("cancelButton")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_scraper)
        button_layout.addWidget(self.cancel_button)
        button_layout.addStretch()
        downloads_tab_layout.addLayout(button_layout)
        self.tabs.addTab(self.downloads_tab, "Downloads / Module Selection")

        # ------------------- AI Generation Tab -------------------
        self.ai_tab = QWidget()
        ai_tab_layout = QVBoxLayout(self.ai_tab)
        # Markdown chat view
        self.message_list = MarkdownTextEdit()
        ai_tab_layout.addWidget(self.message_list)
        # Message input and send
        msg_input_layout = QHBoxLayout()
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("Type your message...")
        self.message_input.returnPressed.connect(self.send_message)
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send_message)
        self.clear_chat_button = QPushButton("Clear Chat")
        self.clear_chat_button.clicked.connect(self.clear_chat)
        msg_input_layout.addWidget(self.message_input)
        msg_input_layout.addWidget(self.send_button)
        msg_input_layout.addWidget(self.clear_chat_button)
        ai_tab_layout.addLayout(msg_input_layout)
        # File add and model select
        file_model_layout = QHBoxLayout()
        self.add_file_button = QPushButton("Add File")
        self.add_file_button.clicked.connect(self.add_file)
        self.model_select = QComboBox()
        self.model_select.setEditable(True)
        self.model_select.setMinimumWidth(260)
        self.model_select.setToolTip("Models are loaded from openrouter.ai")
        self.refresh_models_button = QPushButton("Refresh Models")
        self.refresh_models_button.clicked.connect(self.load_openrouter_models)
        self.settings_button = QPushButton("Model Settings")
        self.settings_button.clicked.connect(self.open_settings_dialog)
        file_model_layout.addWidget(self.add_file_button)
        file_model_layout.addWidget(QLabel("Model:"))
        file_model_layout.addWidget(self.model_select)
        file_model_layout.addWidget(self.refresh_models_button)
        file_model_layout.addWidget(self.settings_button)
        ai_tab_layout.addLayout(file_model_layout)

        # OpenRouter API key
        api_key_layout = QHBoxLayout()
        api_key_label = QLabel("OpenRouter API Key:")
        api_key_label.setObjectName("fieldLabel")
        self.api_key_input = QLineEdit()
        self.api_key_input.setEchoMode(QLineEdit.Password)
        self.api_key_input.setPlaceholderText(
            "sk-or-... (stored in the keychain when remembered)"
        )
        api_key_layout.addWidget(api_key_label)
        api_key_layout.addWidget(self.api_key_input)
        ai_tab_layout.addLayout(api_key_layout)

        # Study material generation
        self.generate_button = QPushButton("Generate Study Material")
        self.generate_button.setToolTip(
            "Choose a module folder and write a study plan, sample questions "
            "and flashcards next to its papers"
        )
        self.generate_button.clicked.connect(self.generate_study_material)
        ai_tab_layout.addWidget(self.generate_button)
        self.tabs.addTab(self.ai_tab, "AI Generation")

        # ------------------- Topic Analysis Tab -------------------
        self.topic_tab = TopicAnalysisTab(
            lambda: self.output_folder,
            lambda: (
                self.api_key_input.text().strip()
                or os.environ.get("OPENROUTER_API_KEY", "").strip(),
                self.model_select.currentText().strip(),
            ),
        )
        self.tabs.addTab(self.topic_tab, "Topic Analysis")

        # ======================================================================
        # Status Bar
        # ======================================================================
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")

        # Persist non-secret state whenever it changes
        self.username_input.textChanged.connect(self.save_settings)
        self.allowed_years_input.textChanged.connect(self.save_settings)
        self.module_list.itemChanged.connect(self.save_settings)
        self.custom_module_list.itemChanged.connect(self.save_settings)
        self.model_select.currentTextChanged.connect(self.save_settings)
        self.remember_password_check.toggled.connect(self._on_remember_toggled)

        self.filter_modules("")
        logger.debug(f"Module picker populated with {self.module_list.count()} modules")

    def apply_theme(self):
        """
        Apply the current theme stylesheet to the application.

        This method retrieves the current theme's stylesheet from the theme
        manager and applies it to the main window, affecting all child widgets.
        The theme system supports both light and dark modes.
        """
        # Get the current theme's stylesheet from the theme manager
        # and apply it to the entire window
        logger.debug(f"Applying theme: {theme.current_theme}")
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setPalette(build_palette(theme.current_theme))
        self.setStyleSheet(theme.get_stylesheet())
        self.topic_tab.apply_theme(theme.current_theme)
        logger.debug("Theme stylesheet applied to window")

    def toggle_theme(self):
        """
        Toggle between light and dark themes.

        This method:
        1. Toggles the theme in the theme manager (which persists the choice)
        2. Applies the new theme
        3. Updates the status bar with information about the current theme
        """
        logger.info("User requested theme toggle")
        # Toggle the theme in the theme manager (light->dark or dark->light)
        theme.toggle_theme()
        self.apply_theme()

        # Update the status bar with information about the current theme
        current_theme = "Dark" if theme.current_theme == "dark" else "Light"
        logger.info(f"Theme toggled to: {current_theme}")
        self.status_bar.showMessage(f"{current_theme} theme applied")

    # ======================================================================
    # Settings persistence
    # ======================================================================
    def restore_settings(self):
        """
        Restore persisted settings into the widgets.

        Secrets (password, API key) are only read back from the OS keychain
        when 'Remember password' was enabled; they are never stored in QSettings.
        """
        logger.info("Restoring settings from QSettings and the keychain")
        self._restoring = True
        try:
            username = self.settings.value("login/username", "")
            if username:
                self.username_input.setText(str(username))

            folder = self.settings.value("paths/output_folder", "")
            if folder:
                self.output_folder = str(folder)
                self.output_display.setText(self.output_folder)

            years = self.settings.value("modules/allowed_years", "")
            if years:
                self.allowed_years_input.setText(str(years))

            temperature = self.settings.value("ai/temperature", 1.0)
            max_tokens = self.settings.value("ai/max_tokens", 512)
            try:
                self._model_settings = {
                    "temperature": float(temperature),
                    "max_tokens": int(max_tokens),
                }
            except (TypeError, ValueError):
                logger.warning("Stored model settings were invalid, using defaults")
                self._model_settings = {"temperature": 1.0, "max_tokens": 512}

            self._preferred_model = str(self.settings.value("ai/model", "") or "")

            selected = self.settings.value("modules/selected", [])
            if isinstance(selected, str):
                selected = [selected]
            if selected:
                self._apply_selected_modules([str(code) for code in selected])

            remember = self.settings.value("login/remember_password", False, type=bool)
            self.remember_password_check.setChecked(bool(remember))
            if remember:
                password = _keyring_get(KEYRING_PASSWORD_ACCOUNT)
                if password:
                    self.password_input.setText(password)
                api_key = _keyring_get(KEYRING_API_KEY_ACCOUNT)
                if api_key:
                    self.api_key_input.setText(api_key)
        finally:
            self._restoring = False
        logger.debug("Settings restored")

    def save_settings(self):
        """
        Persist non-secret state to QSettings.

        Called on change and from closeEvent. Ignored while the UI is still
        being built or while settings are being restored.
        """
        if not getattr(self, "_ui_ready", False) or getattr(self, "_restoring", False):
            return
        try:
            self.settings.setValue("login/username", self.username_input.text())
            self.settings.setValue("paths/output_folder", self.output_folder)
            self.settings.setValue(
                "modules/allowed_years", self.allowed_years_input.text()
            )
            self.settings.setValue("modules/selected", self._selected_module_codes())
            self.settings.setValue(
                "login/remember_password", self.remember_password_check.isChecked()
            )
            self.settings.setValue("ai/model", self.model_select.currentText())
            self.settings.setValue(
                "ai/temperature", float(self._model_settings["temperature"])
            )
            self.settings.setValue(
                "ai/max_tokens", int(self._model_settings["max_tokens"])
            )
            self.settings.sync()
            logger.debug("Settings saved")
        except Exception as exc:
            logger.error(f"Could not save settings: {exc}")

    def save_secrets(self):
        """
        Store or clear secrets in the OS keychain according to the
        'Remember password' checkbox. Secrets are never written to QSettings.
        """
        if not self.remember_password_check.isChecked():
            _keyring_delete(KEYRING_PASSWORD_ACCOUNT)
            _keyring_delete(KEYRING_API_KEY_ACCOUNT)
            logger.info("Remember password disabled; keychain entries cleared")
            return

        password = self.password_input.text()
        if password:
            _keyring_set(KEYRING_PASSWORD_ACCOUNT, password)
        api_key = self.api_key_input.text().strip()
        if api_key:
            _keyring_set(KEYRING_API_KEY_ACCOUNT, api_key)
        logger.info("Secrets saved to the OS keychain")

    def _on_remember_toggled(self, checked):
        """Handle toggling of the 'Remember password' checkbox."""
        logger.info(f"Remember password toggled: {checked}")
        self.save_settings()
        self.save_secrets()

    def closeEvent(self, event):
        """Persist settings and secrets before the window closes."""
        logger.info("Window closing; saving settings")
        self.save_settings()
        self.save_secrets()
        self._wait_for_ai_workers()
        self.topic_tab.shutdown()
        if self._browser_session is not None:
            self._browser_session.close()
            self._browser_session = None
        super().closeEvent(event)

    # ======================================================================
    # Module selection
    # ======================================================================
    def filter_modules(self, text):
        """
        Hide catalogue entries that do not match the filter text.

        Args:
            text (str): The filter string (matched against the item label).
        """
        needle = (text or "").strip().lower()
        visible = 0
        for index in range(self.module_list.count()):
            item = self.module_list.item(index)
            code = str(item.data(Qt.UserRole) or "")
            matches = (
                not needle or needle in item.text().lower() or needle in code.lower()
            )
            item.setHidden(not matches)
            if matches:
                visible += 1
        self.module_count_label.setText(
            f"{visible} of {self.module_list.count()} modules shown"
        )
        logger.debug(f"Module filter '{needle}' -> {visible} visible")

    def select_all_shown_modules(self):
        """Check every catalogue module currently visible under the filter."""
        logger.info("Selecting all visible modules")
        for index in range(self.module_list.count()):
            item = self.module_list.item(index)
            if not item.isHidden():
                item.setCheckState(Qt.Checked)
        self.save_settings()

    def clear_module_selection(self):
        """Uncheck every catalogue and custom module."""
        logger.info("Clearing module selection")
        for widget in (self.module_list, self.custom_module_list):
            for index in range(widget.count()):
                widget.item(index).setCheckState(Qt.Unchecked)
        self.save_settings()

    def _module_item(self, code):
        """Return the catalogue list item for a module code, or None."""
        for index in range(self.module_list.count()):
            item = self.module_list.item(index)
            if str(item.data(Qt.UserRole)) == code:
                return item
        return None

    def _custom_module_codes(self):
        """Return the module codes held in the custom module list."""
        return [
            str(self.custom_module_list.item(index).data(Qt.UserRole))
            for index in range(self.custom_module_list.count())
        ]

    def _checked_custom_module_codes(self):
        """Return the checked module codes from the custom module list."""
        return [
            str(self.custom_module_list.item(index).data(Qt.UserRole))
            for index in range(self.custom_module_list.count())
            if self.custom_module_list.item(index).checkState() == Qt.Checked
        ]

    def _selected_module_codes(self):
        """Return all checked module codes (catalogue first, then custom)."""
        codes = [
            str(self.module_list.item(index).data(Qt.UserRole))
            for index in range(self.module_list.count())
            if self.module_list.item(index).checkState() == Qt.Checked
        ]
        codes.extend(self._checked_custom_module_codes())
        # Remove duplicates while preserving order
        return list(dict.fromkeys(codes))

    def _apply_selected_modules(self, codes):
        """
        Restore a saved selection, adding unknown-but-valid codes as custom modules.

        Args:
            codes (list[str]): Module codes to select.
        """
        logger.debug(f"Restoring selected modules: {codes}")
        for code in codes:
            item = self._module_item(code)
            if item is not None:
                item.setCheckState(Qt.Checked)
            elif MODULE_CODE_PATTERN.match(code):
                self._add_custom_module_item(code, checked=True)
            else:
                logger.warning(f"Ignoring invalid saved module code: {code}")

    def _add_custom_module_item(self, code, checked=True):
        """Add a validated custom module to the custom list widget."""
        if code in self._custom_module_codes():
            logger.debug(f"Custom module {code} already present, skipping")
            return
        item = QListWidgetItem(f"{code} (custom)")
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        item.setData(Qt.UserRole, code)
        self.custom_module_list.addItem(item)
        logger.info(f"Added custom module: {code}")

    def add_custom_module(self):
        """
        Add a custom module code to the module selection list.

        Codes are upper-cased and validated against the Maynooth module code
        format; path-like input is rejected.
        """
        raw_code = self.custom_module_input.text().strip()
        code = raw_code.upper()
        logger.debug(f"Add custom module called with code: '{raw_code}'")

        if not raw_code:
            logger.debug("Empty module code, skipping")
            return
        if "/" in raw_code or "\\" in raw_code or ".." in raw_code:
            logger.warning(f"Rejected path-like module code: {raw_code}")
            QMessageBox.warning(
                self,
                "Invalid module code",
                "Module codes cannot contain path separators or '..'.",
            )
            return
        if not MODULE_CODE_PATTERN.match(code):
            logger.warning(f"Rejected malformed module code: {raw_code}")
            QMessageBox.warning(
                self,
                "Invalid module code",
                f"'{raw_code}' is not a valid module code.\n"
                "Expected two or three letters, three digits and an optional "
                "trailing letter (e.g. CS101, MA201, PH301A).",
            )
            return
        if self._module_item(code) is not None:
            logger.debug(f"Module {code} is already in the catalogue list")
            QMessageBox.information(
                self,
                "Module already listed",
                f"{code} is already in the module list above.",
            )
            return
        if code in self._custom_module_codes():
            logger.debug(f"Module {code} already exists, skipping")
            return

        self._add_custom_module_item(code, checked=True)
        self.custom_module_input.clear()
        self.save_settings()
        logger.debug(f"Custom modules list: {self._custom_module_codes()}")

    def remove_selected_custom_modules(self):
        """
        Remove selected or checked custom module codes from the module selection list.
        """
        logger.info("Removing selected custom modules")
        removed_modules = []

        for index in reversed(range(self.custom_module_list.count())):
            item = self.custom_module_list.item(index)
            if item.isSelected() or item.checkState() == Qt.Checked:
                module_code = str(item.data(Qt.UserRole))
                logger.debug(f"Removing custom module: {module_code}")
                self.custom_module_list.takeItem(index)
                removed_modules.append(module_code)

        if removed_modules:
            logger.info(
                f"Removed {len(removed_modules)} custom modules: {removed_modules}"
            )
            self.save_settings()
        else:
            logger.debug("No custom modules were selected for removal")

    # ======================================================================
    # Scraping
    # ======================================================================
    def select_output_folder(self):
        """
        Open a file dialog to select the output folder for scraped papers.

        This method:
        1. Opens a directory selection dialog
        2. If a directory is selected, updates the output_folder variable
        3. Updates the displayed path in the UI

        The selected folder will be used as the destination for downloaded papers.
        """
        logger.info("Opening output folder selection dialog")
        logger.debug(f"Current output folder: {self.output_folder}")

        # Open a directory selection dialog
        folder_path = QFileDialog.getExistingDirectory(
            self, "Select Output Folder", str(Path(self.output_folder).absolute())
        )

        # If a folder was selected (user didn't cancel the dialog)
        if folder_path:
            logger.info(f"Output folder selected: {folder_path}")
            self.output_folder = folder_path
            self.output_display.setText(folder_path)
            self.save_settings()
        else:
            logger.debug("Output folder selection cancelled by user")

    def start_scraper(self):
        """
        Validate user inputs and start the scraping process.

        This method:
        1. Validates all required input fields
        2. Shows error messages if validation fails
        3. Disables the start button to prevent multiple scraping operations
        4. Creates the Scraper shared by the whole queue, so it logs in once
        5. Starts a ScraperWorker thread for the first module
        6. Updates the UI to show that scraping is in progress

        The actual scraping is performed in a background thread to keep
        the UI responsive during the potentially long-running operation.
        """
        logger.info("=" * 50)
        logger.info("Start scraper button clicked")
        logger.info("=" * 50)

        # Collect all selected modules from the catalogue and custom lists
        selected_modules = self._selected_module_codes()
        logger.debug(f"Selected modules: {selected_modules}")

        username = self.username_input.text().strip()
        if not STUDENT_ID_PATTERN.match(username):
            logger.warning("Validation failed: Student ID is not eight digits")
            QMessageBox.critical(
                self,
                "Error",
                "Please enter a valid 8-digit student ID (e.g. 12345678).",
            )
            return
        if not selected_modules:
            logger.warning("Validation failed: No modules selected")
            QMessageBox.critical(
                self, "Error", "Please select at least one module to download."
            )
            return
        if not self.password_input.text():
            logger.warning("Validation failed: Password is empty")
            QMessageBox.critical(self, "Error", "Password cannot be empty")
            return
        if not self.output_folder:
            logger.warning("Validation failed: Output folder is empty")
            QMessageBox.critical(self, "Error", "Output folder cannot be empty")
            return

        logger.info(f"Validation passed - {len(selected_modules)} modules to scrape")
        logger.debug(f"Username: {username[:4]}****")
        logger.debug(f"Output folder: {self.output_folder}")

        # Prepare UI for Scraping
        logger.debug("Preparing UI for scraping operation")
        self.start_button.setEnabled(False)
        self.start_button.setText("Scraping...")
        self.cancel_button.setEnabled(True)
        self.status_bar.showMessage("Scraping in progress...")
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)

        # Persist the selection now so a crash mid-run does not lose it
        self.save_settings()

        # Start scraping for each selected module, one after another
        self._modules_to_scrape = selected_modules
        self._current_scrape_index = 0
        self._scrape_results = []
        self._cancel_requested = False
        # Inputs are read once, so edits made mid-run do not affect this queue.
        self._queue_login = (username, self.password_input.text())
        self._queue_output_folder = self.output_folder
        allowed_years = parse_allowed_years(self.allowed_years_input.text())
        logger.debug(f"Allowed years: {allowed_years}")
        if self._browser_session is None:
            from platformdirs import user_data_dir

            from .browser import BrowserSession

            storage = user_data_dir("MaynoothPaperPrep", "MaynoothPaperPrep")
            self._browser_session = BrowserSession(storage_path=storage)
        self._queue_scraper = scraper.Scraper(
            allowed_years=allowed_years, fetcher=self._browser_session
        )
        logger.info(f"Starting scrape queue with {len(selected_modules)} modules")
        self._scrape_next_module()

    def _scrape_next_module(self):
        """
        Internal: Start scraping the next module in the selected list.
        Called recursively until all modules are processed or the run is cancelled.
        """
        logger.debug(
            f"_scrape_next_module called - index: {self._current_scrape_index}/"
            f"{len(self._modules_to_scrape)}"
        )

        if self._cancel_requested or self._current_scrape_index >= len(
            self._modules_to_scrape
        ):
            logger.info("Scrape queue is finished")
            self._finish_scrape_queue()
            return

        module_code = self._modules_to_scrape[self._current_scrape_index]
        logger.info(
            f"Starting scrape for module: {module_code} "
            f"({self._current_scrape_index + 1}/{len(self._modules_to_scrape)})"
        )

        username, password = self._queue_login
        self.worker = ScraperWorker(
            username,
            password,
            module_code,
            self._queue_output_folder,
            scraper_instance=self._queue_scraper,
        )
        self.worker.finished.connect(self._on_module_scrape_finished)
        self.worker.progress.connect(self.on_download_progress)
        logger.debug(
            f"ScraperWorker created and signals connected for module: {module_code}"
        )
        self.worker.start()
        logger.debug(f"ScraperWorker thread started for module: {module_code}")
        self.status_bar.showMessage(
            f"Scraping {module_code} "
            f"({self._current_scrape_index + 1}/{len(self._modules_to_scrape)})..."
        )

    def _on_module_scrape_finished(self, success, message):
        """
        Internal: Handle completion of a single module scrape.

        A failure is recorded but never aborts the queue; only cancelling does.
        The per-module summary is shown once the queue stops.
        """
        # run() returns right after emitting; let the thread end before the
        # reference to it is replaced.
        if self.worker is not None:
            self.worker.wait()

        module_code = self._modules_to_scrape[self._current_scrape_index]
        logger.debug(
            f"Module scrape finished: {module_code} - success={success}, message={message}"
        )

        self._scrape_results.append((module_code, bool(success), str(message)))
        if message == scraper.CANCELLED_RESULT:
            logger.info(f"Module {module_code} cancelled")
        elif not success:
            logger.error(f"Module scrape failed for {module_code}: {message}")
        else:
            logger.info(f"Module {module_code} scraped successfully")

        self._current_scrape_index += 1
        self._scrape_next_module()

    def cancel_scraper(self):
        """
        Stop the running queue.

        The current worker is asked to stop; the summary appears once it reports
        back, and no further modules are started.
        """
        if self._queue_scraper is None or self.worker is None:
            logger.debug("Cancel requested with no scrape running")
            return
        logger.info("Cancel button clicked")
        self._cancel_requested = True
        self.cancel_button.setEnabled(False)
        self.status_bar.showMessage("Cancelling...")
        self.worker.cancel()

    def _finish_scrape_queue(self):
        """
        Handle the completion of all scraping operations.

        Restores the UI and shows a per-module summary of what succeeded, what
        failed and, after a cancel, what was not completed.
        """
        logger.info("=" * 50)
        logger.info(
            f"Scraping queue finished - {len(self._scrape_results)} modules processed"
        )
        logger.info("=" * 50)

        logger.debug("Restoring UI state")
        self.start_button.setEnabled(True)
        self.start_button.setText("Start")
        self.cancel_button.setEnabled(False)
        self.progress_bar.setVisible(False)
        self._queue_scraper = None
        self._queue_login = ("", "")

        successes = [result for result in self._scrape_results if result[1]]
        failures = [
            result
            for result in self._scrape_results
            if not result[1] and result[2] != scraper.CANCELLED_RESULT
        ]
        logger.info(
            f"Scrape summary: {len(successes)} succeeded, {len(failures)} failed, "
            f"cancelled={self._cancel_requested}"
        )

        total = len(self._scrape_results)
        if self._cancel_requested:
            total = len(self._modules_to_scrape)
        lines = [f"{len(successes)} of {total} modules completed.", ""]
        for module_code, ok, message in self._scrape_results:
            if ok:
                lines.append(f"{module_code}: OK — {message}")
            elif message == scraper.CANCELLED_RESULT:
                lines.append(f"{module_code}: CANCELLED")
            else:
                lines.append(f"{module_code}: FAILED — {message}")

        if self._cancel_requested:
            for module_code in self._modules_to_scrape[len(self._scrape_results) :]:
                lines.append(f"{module_code}: CANCELLED — not started")
            summary = "\n".join(["Scraping cancelled.", *lines])
            self.status_bar.showMessage("Scraping cancelled")
            QMessageBox.information(self, "Scraping cancelled", summary)
            return

        summary = "\n".join(lines)
        if failures:
            self.status_bar.showMessage(
                f"Scraping finished with {len(failures)} failed module(s)"
            )
            QMessageBox.warning(self, "Scraping finished with errors", summary)
        else:
            self.status_bar.showMessage("Scraping completed successfully!")
            QMessageBox.information(self, "Scraping complete", summary)

    def on_download_progress(self, current, total):
        """
        Update the progress bar based on the current progress of the download.

        Args:
            current (int): The current progress value
            total (int): The total value for the progress
        """
        logger.debug(f"Download progress update: {current}/{total}")
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)

    # ======================================================================
    # AI generation (OpenRouter)
    # ======================================================================
    def load_openrouter_models(self):
        """Fetch the model list from OpenRouter in a background thread."""
        logger.info("Loading OpenRouter model list")
        self.status_bar.showMessage("Loading OpenRouter models...")
        self.model_worker = ModelListWorker(self)
        self.model_worker.models_loaded.connect(self._on_models_loaded)
        self.model_worker.start()

    def _on_models_loaded(self, model_ids):
        """
        Populate the model combo box with the fetched OpenRouter models.

        Args:
            model_ids (list[str]): Model identifiers, empty on failure.
        """
        current = self._preferred_model or self.model_select.currentText()
        if not model_ids:
            logger.warning("No OpenRouter models available; keeping current selection")
            self.status_bar.showMessage(
                "Could not load OpenRouter models - check your connection"
            )
            if self.model_select.count() == 0:
                self.model_select.addItems(["openrouter/auto"])
            return

        logger.info(f"Populating model list with {len(model_ids)} models")
        self.model_select.blockSignals(True)
        self.model_select.clear()
        self.model_select.addItems(model_ids)
        if current:
            index = self.model_select.findText(current)
            if index >= 0:
                self.model_select.setCurrentIndex(index)
            else:
                self.model_select.setCurrentText(current)
        self.model_select.blockSignals(False)
        self.status_bar.showMessage(f"Loaded {len(model_ids)} OpenRouter models")

    def send_message(self):
        """
        Send a message in the AI Generation tab.

        The full conversation history is sent to OpenRouter and the response is
        streamed into the chat view as it arrives. User text is HTML-escaped
        before being inserted into the rich text view.
        """
        # Return in the input field still fires while a reply is streaming
        if not self.send_button.isEnabled():
            logger.debug("A reply is still streaming, ignoring send request")
            return

        text = self.message_input.text().strip()
        logger.debug(f"Send message called with text length: {len(text)}")
        if not text:
            logger.debug("Empty message, ignoring send request")
            return

        api_key = self.api_key_input.text().strip()
        if not api_key:
            logger.warning("No OpenRouter API key configured")
            QMessageBox.warning(
                self,
                "API key required",
                "Please enter your OpenRouter API key before sending a message.",
            )
            return

        model = self.model_select.currentText().strip()
        if not model:
            logger.warning("No model selected")
            QMessageBox.warning(self, "Model required", "Please select a model.")
            return

        logger.info(f"Sending user message with model: {model}")
        self.message_list.append_html(f"<b>You:</b> {html_escape(text)}<br>")
        self.messages.append({"role": "user", "content": text})
        self.message_input.clear()

        self.send_button.setEnabled(False)
        self.status_bar.showMessage("Generating AI response...")
        self.message_list.append_html("<b>AI:</b> ")

        settings = dict(self._model_settings)
        logger.debug(f"Model settings: {settings}")
        self.chat_worker = OpenRouterWorker(
            [dict(message) for message in self.messages], model, api_key, settings, self
        )
        self.chat_worker.chunk.connect(self._on_chat_chunk)
        self.chat_worker.completed.connect(self._on_chat_completed)
        self.chat_worker.error.connect(self._on_chat_error)
        self.chat_worker.start()
        logger.debug("OpenRouterWorker thread started")

    def _on_chat_chunk(self, piece):
        """Append a streamed token to the chat view."""
        self.message_list.append_plain(piece)

    def _on_chat_completed(self, response):
        """Finalise the assistant turn once streaming ends."""
        logger.info(f"OpenRouter response received: {len(response)} characters")
        self.message_list.append_html("<br>")
        if not response.strip():
            logger.warning("OpenRouter returned an empty response")
            self.message_list.append_html("<i>(empty response)</i><br>")
        else:
            self.messages.append({"role": "assistant", "content": response})
        self.send_button.setEnabled(True)
        self.status_bar.showMessage("Ready")
        self._flush_pending_files()

    def _on_chat_error(self, error_msg):
        """Show a streaming error in the chat view and restore the UI."""
        logger.error(f"OpenRouter error: {error_msg}")
        self.message_list.append_html(f"<br><i>{html_escape(error_msg)}</i><br>")
        self.send_button.setEnabled(True)
        self.status_bar.showMessage("Ready")
        self._flush_pending_files()
        QMessageBox.warning(self, "AI request failed", error_msg)

    def clear_chat(self):
        """Clear the chat view and the conversation history."""
        logger.info("Clearing chat history")
        self.messages = []
        self._pending_files = []
        self.message_list.clear()
        self.status_bar.showMessage("Chat cleared")

    def add_file(self):
        """
        Open a PDF and add its text to the AI chat as a user message.

        Extraction (and any OCR) runs in a background thread. The text is sent
        to the model along with the next message.
        """
        logger.info("Opening file selection dialog for AI chat")
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Add File",
            str(Path(self.output_folder).absolute()),
            "PDF files (*.pdf *.PDF)",
        )
        if not file_path:
            logger.debug("File selection cancelled by user")
            return

        logger.info(f"Extracting text for AI chat: {file_path}")
        self.add_file_button.setEnabled(False)
        self.status_bar.showMessage(f"Reading {Path(file_path).name}...")
        self.file_worker = ExtractTextWorker(file_path, self)
        self.file_worker.completed.connect(self._on_file_extracted)
        self.file_worker.error.connect(self._on_file_error)
        self.file_worker.start()

    def _on_file_extracted(self, file_path, text):
        """Queue extracted text and add it to the chat when it is safe to."""
        self.add_file_button.setEnabled(True)
        self._pending_files.append((Path(file_path).name, text))
        if self.send_button.isEnabled():
            self._flush_pending_files()
        else:
            self.status_bar.showMessage(
                "File read - it will be added when the current reply finishes"
            )

    def _flush_pending_files(self):
        """
        Append queued file contents to the conversation and the chat view.

        Never called mid-reply, so a file cannot land inside streamed text or
        between a question and its answer in the history.
        """
        pending, self._pending_files = self._pending_files, []
        for name, text in pending:
            content = f"Contents of the file '{name}':\n\n{text}"
            self.messages.append({"role": "user", "content": content})
            rendered = html_escape(content).replace("\n", "<br>")
            self.message_list.append_html(f"<b>You:</b> {rendered}<br>")
            self.status_bar.showMessage(f"Added {name} to the chat")

    def _on_file_error(self, error_msg):
        """Report an unreadable file and restore the UI."""
        self.add_file_button.setEnabled(True)
        self.status_bar.showMessage("Could not read the file")
        QMessageBox.warning(self, "Could not read file", error_msg)

    def generate_study_material(self):
        """
        Generate study material for a module folder chosen by the user.

        The work runs in a background thread and the output path is reported
        when it finishes.
        """
        api_key = self.api_key_input.text().strip()
        if not api_key:
            logger.warning("No OpenRouter API key configured")
            QMessageBox.warning(
                self,
                "API key required",
                "Please enter your OpenRouter API key before generating "
                "study material.",
            )
            return

        model = self.model_select.currentText().strip()
        if not model:
            logger.warning("No model selected")
            QMessageBox.warning(self, "Model required", "Please select a model.")
            return

        module_dir = QFileDialog.getExistingDirectory(
            self, "Select Module Folder", str(Path(self.output_folder).absolute())
        )
        if not module_dir:
            logger.debug("Module folder selection cancelled by user")
            return

        logger.info(f"Generating study material for {module_dir} with {model}")
        self.generate_button.setEnabled(False)
        self.generate_button.setText("Generating...")
        self.status_bar.showMessage("Generating study material...")
        self.study_worker = StudyMaterialWorker(module_dir, api_key, model, self)
        self.study_worker.completed.connect(self._on_study_material_completed)
        self.study_worker.error.connect(self._on_study_material_error)
        self.study_worker.start()

    def _restore_generate_button(self):
        """Re-enable the generate button after a run."""
        self.generate_button.setEnabled(True)
        self.generate_button.setText("Generate Study Material")

    def _on_study_material_completed(self, output_path):
        """Tell the user where the study material was saved."""
        self._restore_generate_button()
        self.status_bar.showMessage(f"Study material saved to {output_path}")
        QMessageBox.information(
            self, "Study material ready", f"Saved to:\n{output_path}"
        )

    def _on_study_material_error(self, error_msg):
        """Report a generation failure and restore the UI."""
        self._restore_generate_button()
        self.status_bar.showMessage("Study material generation failed")
        QMessageBox.warning(self, "Generation failed", error_msg)

    def _wait_for_ai_workers(self):
        """
        Let file and generation threads finish before the window is destroyed.

        Destroying a running QThread aborts the process, so the window is
        hidden and the close waits for the work to complete.
        """
        running = [
            worker
            for worker in (self.chat_worker, self.file_worker, self.study_worker)
            if worker is not None and worker.isRunning()
        ]
        if not running:
            return
        logger.info("Waiting for background AI work to finish before closing")
        self.hide()
        for worker in running:
            worker.wait()

    def open_settings_dialog(self):
        """
        Open the model settings dialog and store the selected parameters.
        """
        logger.info("Opening model settings dialog")
        dlg = ModelSettingsDialog(self, settings=self._model_settings)
        if dlg.exec() == QDialog.Accepted:
            self._model_settings = dlg.get_settings()
            logger.info(f"Model settings updated: {self._model_settings}")
            self.save_settings()
        else:
            logger.debug("Model settings dialog cancelled")


def run_app():
    """
    Initialize and run the application.

    This is the main entry point for starting the application. It:
    1. Creates a QApplication instance (required for all Qt applications)
    2. Creates the main window
    3. Shows the window
    4. Starts the Qt event loop

    The application will continue running until the user closes the window
    or calls sys.exit() from elsewhere in the code.
    """
    logger.info("=" * 60)
    logger.info("Initializing Qt Application")
    logger.info("=" * 60)

    # Create a QApplication instance
    # QApplication manages the GUI application's control flow and main settings
    logger.debug(f"Command line arguments: {sys.argv}")
    app = QApplication(sys.argv)  # Pass command line arguments to the application
    app.setOrganizationName(SETTINGS_ORGANISATION)
    app.setApplicationName(SETTINGS_APPLICATION)
    logger.debug("QApplication instance created")

    # Create the main window
    logger.info("Creating MainWindow instance")
    window = MainWindow()

    # Show the window
    logger.info("Displaying main window")
    window.show()

    # Start the application's event loop
    # This call will block until the application exits
    logger.info("Starting Qt event loop")
    sys.exit(app.exec())
