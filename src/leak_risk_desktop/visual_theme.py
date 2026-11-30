"""Application-wide light/dark appearance without touching project data."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, Qt
from PySide6.QtGui import QColor, QPalette, QFontDatabase, QFont, QFontMetrics
from PySide6.QtWidgets import QApplication, QPushButton, QStyledItemDelegate, QTableView, QWidget


THEME_KEY = "appearance/theme"
THEMES = (("浅色", "light"), ("深色", "dark"))

COLORS = {
    "light": {
        "window": "#F3F5F9",
        "panel": "#FFFFFF",
        "floating": "#FFFFFF",
        "text": "#202632",
        "muted": "#667085",
        "border": "#E2E7EF",
        "grid": "#E2E7EF",
        "accent": "#0B46D8",
        "selection": "#EAF1FF",
        "selection_text": "#093DC2",
        "input_value": "#202632",
        "input_readonly": "#667085",
        "input_disabled": "#A8AFBA",
        "input_error": "#7F1D1D",
        "input_warning": "#8A4B00",
        "topbar": "#05033D",
        "topbar_text": "#F5F7FF",
        "topbar_muted": "#C4CEE5",
        "sidebar": "#FFFFFF",
        "on_accent": "#FFFFFF",
        "accent_fill": "#0B46D8",
        "accent_hover": "#093DC2",
        "accent_pressed": "#0736A8",
        "progress": "#5D8DF3",
        "subtle": "#F8FAFD",
        "header": "#EFF3FA",
        "disabled_bg": "#F0F2F6",
        "success": "#12BFA5",
        "success_text": "#087D6C",
        "success_bg": "#EAF8F4",
        "warning": "#FFB020",
        "warning_bg": "#FFF8E8",
        "warning_border": "#F3DBAA",
        "error": "#F45B69",
        "error_bg": "#FFF1F3",
        "danger_text": "#BC3548",
        "danger_border": "#E9B6BE",
        "soft_blue_border": "#CBDCFB",
        "scroll_handle": "#ACB7C8",
        "scroll_border": "#94A2B7",
        "scroll_hover": "#8595AE",
    },
    "dark": {
        "window": "#111827",
        "panel": "#1F2937",
        "floating": "#273449",
        "text": "#E5E7EB",
        "muted": "#AAB6C6",
        "border": "#46546A",
        "grid": "#46546A",
        "accent": "#8CB4FF",
        "selection": "#223E69",
        "selection_text": "#EAF1FF",
        "input_value": "#E5E7EB",
        "input_readonly": "#9BB8C7",
        "input_disabled": "#7F8B9B",
        "input_error": "#FEE2E2",
        "input_warning": "#FCD34D",
        "topbar": "#05033D",
        "topbar_text": "#F5F7FF",
        "topbar_muted": "#C4CEE5",
        "sidebar": "#182235",
        "on_accent": "#FFFFFF",
        "accent_fill": "#0B46D8",
        "accent_hover": "#093DC2",
        "accent_pressed": "#0736A8",
        "progress": "#0B46D8",
        "subtle": "#202B3D",
        "header": "#273449",
        "disabled_bg": "#202B3D",
        "success": "#12BFA5",
        "success_text": "#74DBC8",
        "success_bg": "#153D39",
        "warning": "#FFB020",
        "warning_bg": "#3E2F16",
        "warning_border": "#88652E",
        "error": "#F45B69",
        "error_bg": "#451F2B",
        "danger_text": "#FDA5AF",
        "danger_border": "#AB5364",
        "soft_blue_border": "#45669A",
        "scroll_handle": "#64748B",
        "scroll_border": "#8A9AB1",
        "scroll_hover": "#8493A8",
    },
}


def normalize_theme(value) -> str:
    return "dark" if str(value).lower() == "dark" else "light"


def settings() -> QSettings:
    # Keep UI preferences beside other per-user runtime data, never in a
    # project document.  The override is used only by isolated acceptance.
    base = Path(os.environ.get("WELLSTATIONRISK_SETTINGS_DIR") or
                (Path(os.environ.get("LOCALAPPDATA") or Path.home()) /
                 "WellStationRisk" / "V0.5.0"))
    base.mkdir(parents=True, exist_ok=True)
    return QSettings(str(base / "ui-preferences.ini"), QSettings.Format.IniFormat)


def read_theme_preference() -> str:
    return normalize_theme(settings().value(THEME_KEY, "light"))


def write_theme_preference(theme: str) -> None:
    store = settings()
    store.setValue(THEME_KEY, normalize_theme(theme))
    store.sync()


def current_theme() -> str:
    app = QApplication.instance()
    return normalize_theme(app.property("visualTheme") if app is not None else "light")


def theme_colors(theme: str | None = None) -> dict[str, str]:
    return COLORS[normalize_theme(theme or current_theme())]


def _stylesheet(theme: str) -> str:
    root = Path(__file__).resolve().parent
    text = (root / "theme.qss").read_text(encoding="utf-8")
    if normalize_theme(theme) == "dark":
        text += "\n" + (root / "theme_dark.qss").read_text(encoding="utf-8")
    for name, value in theme_colors(theme).items():
        text = text.replace(f"@{name.upper()}@", value)
    return text


class InputValueItemDelegate(QStyledItemDelegate):
    """Colour only user-editable table values; result cells keep their roles."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        editable = bool(index.flags() & Qt.ItemFlag.ItemIsEditable)
        enabled = bool(index.flags() & Qt.ItemFlag.ItemIsEnabled)
        explicit_colour = index.data(Qt.ItemDataRole.ForegroundRole)
        if editable and enabled and explicit_colour is None:
            option.palette.setColor(QPalette.ColorRole.Text, QColor(theme_colors()["input_value"]))
            font = option.font
            font.setWeight(QFont.Weight.Medium)
            option.font = font


def _install_table_delegate(table: QTableView) -> None:
    if table.property("inputValueDelegateInstalled"):
        return
    table.setItemDelegate(InputValueItemDelegate(table))
    table.setProperty("inputValueDelegateInstalled", True)


class _InputValueStyleInstaller(QObject):
    def eventFilter(self, watched, event):
        if isinstance(watched, QTableView) and event.type() in {
            QEvent.Type.Polish, QEvent.Type.Show,
        }:
            _install_table_delegate(watched)
        return False


def install_input_value_styling(root: QWidget | QApplication) -> None:
    """Install the editable-cell rule on current and subsequently shown tables."""
    app = QApplication.instance()
    if app is not None and not hasattr(app, "_input_value_style_installer"):
        app._input_value_style_installer = _InputValueStyleInstaller(app)
        app.installEventFilter(app._input_value_style_installer)
    tables = []
    if isinstance(root, QTableView):
        tables.append(root)
    if isinstance(root, QWidget):
        tables.extend(root.findChildren(QTableView))
    elif isinstance(root, QApplication):
        tables.extend(widget for widget in root.allWidgets() if isinstance(widget, QTableView))
    for table in tables:
        _install_table_delegate(table)


def _palette(theme: str) -> QPalette:
    c = theme_colors(theme)
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(c["window"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(c["panel"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(c["floating"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["floating"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(c["panel"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(c["selection"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(c["selection_text"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["muted"]))
    palette.setColor(QPalette.ColorRole.Link, QColor(c["accent"]))
    disabled = QPalette.ColorGroup.Disabled
    palette.setColor(disabled, QPalette.ColorRole.Text, QColor(c["input_disabled"]))
    palette.setColor(disabled, QPalette.ColorRole.ButtonText, QColor(c["input_disabled"]))
    palette.setColor(disabled, QPalette.ColorRole.WindowText, QColor(c["input_disabled"]))
    return palette


def apply_application_theme(theme: str) -> str:
    """Apply one theme globally so dialogs and combo popups are included."""
    value = normalize_theme(theme)
    app = QApplication.instance()
    if app is None:
        return value
    # Windows' offscreen platform may not enumerate system fonts. Register the
    # installed faces once when unavailable; never change the application font.
    # YaHei supplies Chinese; Segoe UI supplies real Unicode subscript glyphs.
    if os.name == 'nt' and not app.property('titleFontFallbackChecked'):
        font_dir = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        for family, files, probe in (
            ('Microsoft YaHei UI', ('msyh.ttc', 'msyhbd.ttc'), '井'),
            ('Segoe UI', ('segoeui.ttf', 'segoeuib.ttf'), '₂₄'),
        ):
            metrics = QFontMetrics(QFont(family))
            if family not in QFontDatabase.families() or not all(metrics.inFontUcs4(ord(c)) for c in probe):
                for name in files:
                    path = font_dir / name
                    if path.is_file():
                        QFontDatabase.addApplicationFont(str(path))
        app.setProperty('titleFontFallbackChecked', True)
    app.setProperty("visualTheme", value)
    app.setPalette(_palette(value))
    app.setStyleSheet(_stylesheet(value))
    install_input_value_styling(app)
    for widget in app.allWidgets():
        if isinstance(widget, QTableView):
            widget.viewport().update()
    # Repaint the existing navigation glyphs; keep controls and connections.
    from .window import nav_icon
    for window in app.topLevelWidgets():
        for index, button in enumerate(window.findChildren(QPushButton, 'NavButton')):
            button.setIcon(nav_icon(index))
    return value


def notify_theme_widgets(root: QWidget, theme: str) -> None:
    """Refresh custom-painted widgets without rebuilding page state."""
    install_input_value_styling(root)
    for widget in root.findChildren(QWidget):
        callback = getattr(widget, "on_visual_theme_changed", None)
        if callable(callback):
            callback(normalize_theme(theme))


def plot_font():
    """Keep Chinese labels and supply chemical subscripts missing from YaHei."""
    from matplotlib.font_manager import FontProperties
    return FontProperties(family=['Microsoft YaHei', 'DejaVu Sans'])


def style_matplotlib_figure(figure, theme: str | None = None) -> None:
    """Theme figure chrome while preserving plotted data colours and scales."""
    c = theme_colors(theme)
    figure.set_facecolor(c["window"])
    for axes in figure.axes:
        axes.set_facecolor(c["panel"])
        axes.tick_params(colors=c["text"],which="both")
        axes.xaxis.label.set_color(c["text"])
        axes.yaxis.label.set_color(c["text"])
        axes.title.set_color(c["text"])
        axes.xaxis.get_offset_text().set_color(c["text"])
        axes.yaxis.get_offset_text().set_color(c["text"])
        for spine in axes.spines.values():
            spine.set_color(c["border"])
        for line in (*axes.get_xgridlines(), *axes.get_ygridlines()):
            line.set_color(c["grid"])
        for text in axes.texts:
            if str(text.get_color()).lower() in {"black", "#000000", "k"}:
                text.set_color(c["text"])
        legend = axes.get_legend()
        if legend is not None:
            legend.get_frame().set_facecolor(c["floating"])
            legend.get_frame().set_edgecolor(c["border"])
            for text in legend.get_texts():
                text.set_color(c["text"])


__all__ = [
    "COLORS", "THEMES", "THEME_KEY", "apply_application_theme",
    "current_theme", "InputValueItemDelegate", "install_input_value_styling",
    "notify_theme_widgets", "read_theme_preference",
    "style_matplotlib_figure", "theme_colors", "write_theme_preference",
]
