"""Module 1 atomic region draft UI v0.1; separate from frozen P0/P1 entries."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow

def main() -> int:
    app=QApplication(sys.argv); window=M1AggregateMainWindow(); window.show()
    return app.exec()

if __name__=='__main__': raise SystemExit(main())
