"""Independent P1-2A launcher. Frozen P0/P1-1 launchers remain unchanged."""
from pathlib import Path
import sys
def main()->int:
    sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))
    import argparse
    p=argparse.ArgumentParser(description='P1-2A controlled steady Gaussian only')
    p.add_argument('--workspace',type=Path);p.add_argument('--readonly',action='store_true');args=p.parse_args()
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont
    from leak_risk_desktop.p12_window import P12MainWindow
    app=QApplication(sys.argv[:1]);app.setFont(QFont('Microsoft YaHei UI',10));w=P12MainWindow()
    if args.workspace:w.open_project(args.workspace,readonly=args.readonly)
    w.show();return app.exec()
if __name__=='__main__':sys.exit(main())
