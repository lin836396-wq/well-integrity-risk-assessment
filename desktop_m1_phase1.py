"""Start the Module 1 phase-1 engineering desktop UI."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtWidgets import QApplication
from leak_risk_desktop.m1_window import M1Phase1MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    window = M1Phase1MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
