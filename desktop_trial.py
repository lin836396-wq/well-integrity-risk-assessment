"""Visible local internal-test launcher; does not alter frozen entry points."""
from pathlib import Path
import sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication,QMessageBox
from leak_risk_desktop import SYSTEM_NAME
from leak_risk_desktop.window import application_icon_path
from leak_risk_desktop.trial_window import TrialMainWindow

def main():
    if len(sys.argv)==4 and sys.argv[1]=='--verify-heavy-project':
        from leak_risk_desktop.heavy_project_probe import main as verify_heavy
        return verify_heavy(*sys.argv[2:])
    if len(sys.argv)==5 and sys.argv[1]=='--verify-project-migration':
        from leak_risk_desktop.migration_probe import main as verify_migration
        return verify_migration(*sys.argv[2:])
    logging.basicConfig(level=logging.WARNING)
    app=QApplication(sys.argv)
    app.setApplicationName(SYSTEM_NAME);app.setApplicationVersion('0.5.94')
    app.setOrganizationName('WellStationRisk')
    if len(sys.argv)==4 and sys.argv[1]=='--verify-saved-heavy-risk':
        from leak_risk_desktop.saved_heavy_risk_probe import run
        return run(app, sys.argv[2], sys.argv[3])
    if len(sys.argv)==4 and sys.argv[1]=='--verify-system-release':
        from leak_risk_desktop.system_release_probe import run
        return run(app, sys.argv[2], sys.argv[3])
    icon=QIcon(str(application_icon_path()))
    if not icon.isNull():app.setWindowIcon(icon)
    window=TrialMainWindow()
    if len(sys.argv)>1:window.open_project(sys.argv[1])
    window.show()
    return app.exec()

if __name__=='__main__':raise SystemExit(main())
