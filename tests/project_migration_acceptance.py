"""Targeted transfer test using existing real projects; never solves."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from leak_risk_desktop.project_transfer import export_project, import_project, inventory
from leak_risk_desktop.workspace import WorkspaceSession, digest
from leak_risk_desktop.trial_workspace import TrialScenarioWorkspace

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT/'04_计算与测试结果'/'109_项目迁移_V0.5.1'


def main():
    import faulthandler
    faulthandler.dump_traceback_later(90, repeat=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    test_root = Path(tempfile.mkdtemp(prefix='井站 Project Migration ', dir=os.environ['TEMP']))
    report = dict(test_root=str(test_root), solver_started=False, projects=[])
    for title in ('测试稳态扩散-1','测试动态扩散-1'):
        original = ROOT/'案例测试'/(title+'.json')
        before = {p: digest(p.read_bytes()) for p in (ROOT/'案例测试').rglob('*') if p.is_file()}
        package=OUTPUT/(title+'.wsrproject')
        if package.exists():
            package=OUTPUT/(title+'_'+test_root.name[-8:]+'.wsrproject')
        print('EXPORT', title, flush=True)
        export_project(original,package)
        print('IMPORT', title, flush=True)
        migrated=import_project(package,test_root/title)
        _, files=inventory(migrated)
        source_data, source_files=inventory(original)
        assert {n:digest(p.read_bytes()) for n,p in files.items()} == {n:digest(p.read_bytes()) for n,p in source_files.items()}
        # Preserve the original absolute-index bytes in a separate legacy copy.
        legacy_dir=test_root/(title+' 旧版复制')
        shutil.copytree(migrated.parent,legacy_dir)
        legacy=legacy_dir/original.name
        shutil.copy2(original,legacy)
        session=WorkspaceSession();session.open(legacy)
        assert all(not error for _,_,error in TrialScenarioWorkspace(session).items())
        session.save()
        assert list(legacy_dir.glob('*.before-portable-*.bak'))
        assert not Path(json.loads(legacy.read_text(encoding='utf-8'))['m1_database']).is_absolute()
        # Exact missing companion and wrong-project data must not be substituted.
        first=next(iter(session.document.scenario_refs)); missing=Path(first.path)
        hold=missing.with_suffix('.held'); missing.rename(hold)
        try:
            try: inventory(legacy)
            except ValueError as exc:
                assert missing.name in str(exc)
                missing_message=str(exc)
            else: raise AssertionError('缺失文件被错误接受')
        finally: hold.rename(missing)
        env=dict(os.environ,QT_QPA_PLATFORM='offscreen',PYTHONPATH=str(ROOT/'02_软件源代码'/'src'))
        print('UI', title, flush=True)
        subprocess.run([sys.executable,'-B',str(ROOT/'02_软件源代码'/'desktop_trial.py'),
                        '--verify-project-migration',str(migrated),str(OUTPUT/title),str(ROOT/'案例测试')],
                       env=env,check=True,timeout=180)
        assert before == {p:digest(p.read_bytes()) for p in before}
        report['projects'].append(dict(name=title,package=str(package),migrated=str(migrated),
                                       original_bytes_unchanged=True,legacy_backup=True,missing_message=missing_message))
    (OUTPUT/'迁移验收.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=='__main__':main()
