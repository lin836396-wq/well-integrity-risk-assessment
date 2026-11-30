"""Independent P0-A desktop launcher. Existing main.py remains untouched."""
from pathlib import Path
import sys

def main() -> int:
    sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))
    import argparse
    parser=argparse.ArgumentParser(description='P0-A project workspace; no model execution')
    parser.add_argument('--workspace',type=Path)
    parser.add_argument('--readonly',action='store_true')
    args=parser.parse_args()
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont
    from leak_risk_desktop.window import MainWindow
    app=QApplication(sys.argv[:1]);app.setFont(QFont('Microsoft YaHei UI',10))
    window=MainWindow()
    if args.workspace:window.open_project(args.workspace,readonly=args.readonly)
    window.show()
    return app.exec()

if __name__=='__main__':sys.exit(main())
