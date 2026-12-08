"""
Styling for the Maynooth Paper Prep application.

Themes are defined as token dictionaries. One QSS template consumes the
tokens, so light and dark share a single selector tree. Change a colour in
_TOKENS and every widget that uses it updates.
"""

import logging

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QPalette

logger = logging.getLogger(__name__)

# Keep these in step with ui/windows.py so both modules share one settings store
SETTINGS_ORGANISATION = "MaynoothPaperPrep"
SETTINGS_APPLICATION = "MaynoothPaperPrep"
THEME_SETTINGS_KEY = "ui/theme"

# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------
# Academic palette: deep navy, maroon, warm beige, light blue.
# Light theme reads as parchment and ink. Dark theme reads as navy and chalk.
_TOKENS = {
    "light": {
        "bg": "#f7f3ec",            # window background, warm parchment
        "surface": "#fffdf8",       # cards and panels
        "surface_alt": "#f1ebe1",   # secondary surfaces, tab strip
        "border": "#d8cfc0",        # default border
        "border_strong": "#b8a88f",  # hover and emphasis border
        "text": "#1f1b16",          # primary text, warm near-black
        "text_muted": "#6b6257",    # secondary text
        "accent": "#1b2a4a",        # deep navy, primary action
        "accent_hover": "#243b63",
        "accent_pressed": "#0f1a2e",
        "accent_text": "#ffffff",
        "secondary": "#7a1f2b",     # maroon, destructive or cancel
        "secondary_hover": "#9a2a38",
        "selection_bg": "#1b2a4a",
        "selection_text": "#ffffff",
        "disabled_bg": "#e2dacd",
        "disabled_border": "#c9bead",
        "scrollbar_bg": "#efe9df",
        "scrollbar_handle": "#c8bca8",
        "input_bg": "#fffdf8",
        "input_border": "#d8cfc0",
        "input_focus_border": "#1b2a4a",
        "radius": "6px",
        "radius_sm": "4px",
        "font_family": '"Helvetica Neue", Arial, sans-serif',
        "font_size": "13px",
        "title_font_family": 'Georgia, "Times New Roman", serif',
        "title_font_size": "20px",
    },
    "dark": {
        "bg": "#10192b",            # deep navy, near-black
        "surface": "#16223a",       # cards and panels
        "surface_alt": "#1d2b46",   # secondary surfaces, tab strip
        "border": "#2a3a58",
        "border_strong": "#3e5274",
        "text": "#e8e6e1",          # warm chalk
        "text_muted": "#9aa4b5",
        "accent": "#7fb0d9",        # light blue, primary action
        "accent_hover": "#a0c8e8",
        "accent_pressed": "#5a8bb5",
        "accent_text": "#10192b",
        "secondary": "#c0505f",     # maroon, lifted for navy
        "secondary_hover": "#d8707e",
        "selection_bg": "#7fb0d9",
        "selection_text": "#10192b",
        "disabled_bg": "#1a2740",
        "disabled_border": "#2a3a58",
        "scrollbar_bg": "#10192b",
        "scrollbar_handle": "#2a3a58",
        "input_bg": "#0e1626",
        "input_border": "#2a3a58",
        "input_focus_border": "#7fb0d9",
        "radius": "6px",
        "radius_sm": "4px",
        "font_family": '"Helvetica Neue", Arial, sans-serif',
        "font_size": "13px",
        "title_font_family": 'Georgia, "Times New Roman", serif',
        "title_font_size": "20px",
    },
}

# ---------------------------------------------------------------------------
# QSS template
# ---------------------------------------------------------------------------
# Literal QSS braces are safe because substitution uses %()s, not str.format.
_STYLESHEET_TEMPLATE = """
QMainWindow {
    background-color: %(bg)s;
}
QWidget {
    color: %(text)s;
    font-family: %(font_family)s;
    font-size: %(font_size)s;
}
QLabel#titleLabel {
    font-family: %(title_font_family)s;
    font-size: %(title_font_size)s;
    font-weight: bold;
    color: %(accent)s;
}
QTabWidget::pane {
    border: 1px solid %(border)s;
    border-radius: %(radius)s;
    background: %(surface)s;
    margin-top: 8px;
}
QTabBar::tab {
    background: %(surface_alt)s;
    border: 1px solid %(border)s;
    border-bottom: none;
    border-radius: %(radius)s %(radius)s 0 0;
    min-width: 120px;
    min-height: 28px;
    padding: 6px 16px;
    font-weight: bold;
    color: %(text_muted)s;
}
QTabBar::tab:selected {
    background: %(surface)s;
    color: %(accent)s;
    border-bottom: 2px solid %(accent)s;
}
QTabBar::tab:!selected {
    margin-top: 2px;
}
QGroupBox {
    font-size: 14px;
    font-weight: bold;
    border: 1px solid %(border)s;
    border-radius: %(radius_sm)s;
    margin-top: 1.5ex;
    padding-top: 10px;
    background-color: %(surface)s;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top center;
    padding: 0 10px;
    color: %(accent)s;
}
QLineEdit {
    border: 1px solid %(input_border)s;
    border-radius: %(radius_sm)s;
    padding: 6px;
    background-color: %(input_bg)s;
    color: %(text)s;
}
QLineEdit:focus {
    border-color: %(input_focus_border)s;
    background-color: %(input_bg)s;
}
QLabel#fieldLabel {
    font-weight: bold;
    color: %(text)s;
}
QPushButton {
    border: 1px solid %(border)s;
    border-radius: %(radius_sm)s;
    padding: 6px 12px;
    background-color: %(surface_alt)s;
    color: %(text)s;
}
QPushButton:hover {
    background-color: %(surface)s;
    border-color: %(border_strong)s;
}
QPushButton:pressed {
    background-color: %(border)s;
}
QPushButton#startButton {
    background-color: %(accent)s;
    color: %(accent_text)s;
    border: 1px solid %(accent)s;
    font-weight: bold;
    min-width: 120px;
    min-height: 30px;
}
QPushButton#startButton:hover {
    background-color: %(accent_hover)s;
}
QPushButton#startButton:pressed {
    background-color: %(accent_pressed)s;
}
QPushButton#startButton:disabled {
    background-color: %(disabled_bg)s;
    border-color: %(disabled_border)s;
    color: %(text_muted)s;
}
QPushButton#cancelButton {
    background-color: %(secondary)s;
    color: %(accent_text)s;
    border: 1px solid %(secondary)s;
    font-weight: bold;
}
QPushButton#cancelButton:hover {
    background-color: %(secondary_hover)s;
}
QPushButton#browseButton {
    min-width: 80px;
}
QPushButton#themeButton {
    min-width: 30px;
    min-height: 30px;
    border-radius: 15px;
    padding: 3px;
}
QPushButton#settingsButton {
    min-width: 100px;
}
QCheckBox {
    spacing: 5px;
    font-size: 13px;
    padding: 2px 0px 2px 2px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
}
QCheckBox::indicator:unchecked {
    border: 1px solid %(border)s;
    background-color: %(input_bg)s;
}
QCheckBox::indicator:checked {
    border: 1px solid %(accent)s;
    background-color: %(accent)s;
}
QProgressBar {
    border: 1px solid %(border)s;
    border-radius: %(radius_sm)s;
    background: %(surface_alt)s;
    height: 20px;
    text-align: center;
    font-weight: bold;
    color: %(text)s;
}
QProgressBar::chunk {
    background-color: %(accent)s;
    border-radius: %(radius_sm)s;
}
QTextEdit, QListWidget {
    background: %(input_bg)s;
    border: 1px solid %(border)s;
    border-radius: %(radius_sm)s;
    font-size: 13px;
    color: %(text)s;
}
QListWidget::item {
    padding: 3px 6px;
}
QListWidget::item:selected {
    background: %(selection_bg)s;
    color: %(selection_text)s;
}
QSpinBox, QDoubleSpinBox {
    border: 1px solid %(input_border)s;
    border-radius: %(radius_sm)s;
    padding: 4px;
    background: %(input_bg)s;
    color: %(text)s;
}
QComboBox {
    border: 1px solid %(input_border)s;
    border-radius: %(radius_sm)s;
    padding: 4px 8px;
    background: %(input_bg)s;
    min-width: 120px;
    color: %(text)s;
}
QComboBox QAbstractItemView {
    border: 1px solid %(border)s;
    background: %(surface)s;
    selection-background-color: %(selection_bg)s;
    selection-color: %(selection_text)s;
}
QDialog {
    background: %(surface)s;
    color: %(text)s;
}
QDialog QLineEdit {
    background: %(input_bg)s;
    color: %(text)s;
    border: 1px solid %(input_border)s;
}
QDialog QLabel {
    color: %(text)s;
}
QDialog QPushButton {
    background: %(surface_alt)s;
    color: %(text)s;
    border: 1px solid %(border)s;
}
QDialog QPushButton:hover {
    background: %(accent)s;
    color: %(accent_text)s;
}
QStatusBar {
    background-color: %(surface_alt)s;
    color: %(text_muted)s;
    border-top: 1px solid %(border)s;
}
QScrollBar:vertical {
    border: none;
    background: %(scrollbar_bg)s;
    width: 10px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: %(scrollbar_handle)s;
    min-height: 20px;
    border-radius: 5px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


def tokens_for(theme_name):
    """Return the token dictionary for a theme name, defaulting to light."""
    return _TOKENS.get(theme_name, _TOKENS["light"])


def build_stylesheet(theme_name):
    """Build the QSS string for a theme name from its tokens."""
    return _STYLESHEET_TEMPLATE % tokens_for(theme_name)


def build_palette(theme_name):
    """Build a QPalette for a theme name.

    QSS does not reach every native-drawn element (table check indicators,
    alternating rows, tooltips, menus). The palette fills those gaps.
    """
    t = tokens_for(theme_name)

    def c(key):
        return QColor(t[key])

    role = QPalette.ColorRole
    group = QPalette.ColorGroup

    palette = QPalette()
    palette.setColor(role.Window, c("bg"))
    palette.setColor(role.WindowText, c("text"))
    palette.setColor(role.Base, c("input_bg"))
    palette.setColor(role.AlternateBase, c("surface_alt"))
    palette.setColor(role.Text, c("text"))
    palette.setColor(role.Button, c("surface_alt"))
    palette.setColor(role.ButtonText, c("text"))
    palette.setColor(role.Highlight, c("accent"))
    palette.setColor(role.HighlightedText, c("accent_text"))
    palette.setColor(role.ToolTipBase, c("surface_alt"))
    palette.setColor(role.ToolTipText, c("text"))
    palette.setColor(role.PlaceholderText, c("text_muted"))
    palette.setColor(role.Mid, c("border"))
    palette.setColor(role.Midlight, c("border_strong"))
    palette.setColor(role.Dark, c("border_strong"))
    palette.setColor(role.Light, c("surface"))
    for r in (
        role.WindowText,
        role.Text,
        role.ButtonText,
        role.HighlightedText,
    ):
        palette.setColor(group.Disabled, r, c("text_muted"))
    return palette


class AppTheme:
    """Manages application themes and provides easy access to stylesheets"""

    def __init__(self):
        logger.debug("Initializing AppTheme instance")
        self._settings = QSettings(SETTINGS_ORGANISATION, SETTINGS_APPLICATION)
        self.current_theme = self._restore_theme()
        logger.info(f"Current theme set to: {self.current_theme}")

    def _restore_theme(self):
        """Read the persisted theme, falling back to light on anything unexpected."""
        try:
            stored = self._settings.value(THEME_SETTINGS_KEY, "light")
        except Exception as exc:  # a broken settings backend must not break startup
            logger.warning(f"Could not read stored theme: {exc}")
            return "light"
        if stored in ("light", "dark"):
            logger.debug(f"Restored theme from settings: {stored}")
            return stored
        logger.debug(f"No valid stored theme (found {stored!r}); defaulting to light")
        return "light"

    def _persist_theme(self):
        """Write the current theme to QSettings."""
        try:
            self._settings.setValue(THEME_SETTINGS_KEY, self.current_theme)
            self._settings.sync()
            logger.debug(f"Persisted theme: {self.current_theme}")
        except Exception as exc:
            logger.warning(f"Could not persist theme: {exc}")

    def get_stylesheet(self):
        """Return the stylesheet for the current theme."""
        logger.debug(f"Getting stylesheet for theme: {self.current_theme}")
        return build_stylesheet(self.current_theme)

    def tokens(self):
        """Return the token dictionary for the current theme."""
        return tokens_for(self.current_theme)

    def set_theme(self, theme_name):
        """Set the current theme to either 'light' or 'dark'."""
        logger.info(f"Attempting to set theme to: {theme_name}")
        if theme_name in ["light", "dark"]:
            old_theme = self.current_theme
            self.current_theme = theme_name
            logger.info(f"Theme changed from '{old_theme}' to '{self.current_theme}'")
            self._persist_theme()
        else:
            logger.warning(
                f"Invalid theme name provided: {theme_name}. Must be 'light' or 'dark'"
            )

    def toggle_theme(self):
        """Toggle between light and dark themes."""
        old_theme = self.current_theme
        self.current_theme = "dark" if self.current_theme == "light" else "light"
        logger.info(f"Theme toggled from '{old_theme}' to '{self.current_theme}'")
        self._persist_theme()


# Create a singleton instance for easy access
theme = AppTheme()

# Export the theme instance
__all__ = ["theme", "build_stylesheet", "tokens_for", "AppTheme"]
