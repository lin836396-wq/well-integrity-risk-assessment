"""Focused UI acceptance for the approved gold/black application icon."""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.window import application_icon_path, application_icon_png_path


def main() -> None:
    output = Path(os.environ.get("ICON_ACCEPTANCE_OUTPUT", "icon_homepage.png"))
    output.parent.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    window.resize(960, 600)
    window.show()
    QApplication.processEvents()

    pixmap = window.app_icon.pixmap()
    assert not window.windowIcon().isNull()
    assert window.app_icon.isVisible()
    assert (window.app_icon.width(), window.app_icon.height()) == (40, 40)
    assert pixmap is not None and not pixmap.isNull()
    assert not window.app_icon.geometry().intersects(window.title.geometry())
    assert window.compact_header.height() <= 90
    assert application_icon_path().is_file()
    assert application_icon_png_path().is_file()
    with Image.open(application_icon_png_path()) as source:
        assert source.mode == "RGBA"
        assert source.getpixel((0, 0))[3] == 0
    with Image.open(application_icon_path()) as icon:
        assert icon.ico.sizes() == {
            (16, 16), (24, 24), (32, 32), (48, 48),
            (64, 64), (128, 128), (256, 256),
        }
    assert window.grab().save(str(output), "PNG")
    print({
        "output": str(output),
        "window": (window.width(), window.height()),
        "header_height": window.compact_header.height(),
        "icon_logical": (window.app_icon.width(), window.app_icon.height()),
        "pixmap_pixels": (pixmap.width(), pixmap.height()),
        "pixmap_dpr": pixmap.devicePixelRatioF(),
    })
    window.close()


if __name__ == "__main__":
    main()
