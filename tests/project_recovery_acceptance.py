"""Focused real-project recovery check; no solver and no source data writes."""
import json
from pathlib import Path
import shutil
import tempfile

from leak_risk_desktop.project_transfer import recover_from_folder, inventory
from leak_risk_desktop.workspace import digest


def main(root):
    root = Path(root).resolve()
    evidence = root/'04_计算与测试结果/109_项目迁移_V0.5.1'
    original = root/'案例测试/测试动态扩散-1.json'
    before = digest(original.read_bytes())
    work = Path(tempfile.mkdtemp(prefix='井站 Recovery 中文 '))
    loose = work/original.name
    shutil.copy2(original, loose)
    recovered = recover_from_folder(loose, original.parent, work/'恢复副本')
    _, files = inventory(recovered)
    backup = recovered.with_name(recovered.name+'.before-migration.bak')
    assert backup.read_bytes() == original.read_bytes()
    assert digest(original.read_bytes()) == before
    # Another project's otherwise healthy files must not repair this one.
    mismatch = work/'错误来源'; mismatch.mkdir()
    shutil.copy2(root/'案例测试/测试稳态扩散-1.json', mismatch/original.name)
    try:
        recover_from_folder(loose, mismatch, work/'不应生成')
    except ValueError as exc:
        reason = str(exc)
        assert '身份或场景修订不一致' in reason
    else:
        raise AssertionError('错误项目未被拒绝')
    report = dict(passed=True, recovered=str(recovered), files=len(files),
                  backup_verified=True, original_unchanged=True, wrong_project_rejected=reason)
    (evidence/'恢复入口验收.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    import sys
    main(sys.argv[1])
