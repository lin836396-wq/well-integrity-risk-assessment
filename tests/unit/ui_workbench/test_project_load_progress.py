"""Progress and failure-close checks for the two project loading entries."""
import json
import errno
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from leak_risk_desktop.project_locations import read_import_root, resolve_import_root, write_import_root
from leak_risk_desktop.project_transfer import PACKAGE_VERSION, import_project, import_project_to_root
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.workspace import Workspace, WorkspaceSession, digest


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def saved_project(path: Path, name: str):
    document = Workspace(workspace_id=uuid4().hex, name=name)
    path.write_text(json.dumps(document.model_dump(mode="json"), ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    return path


def project_package(project: Path, package: Path):
    content = project.read_bytes()
    document = json.loads(content)
    manifest = dict(format=PACKAGE_VERSION, project=project.name, workspace_id=document["workspace_id"],
                    includes_results=True, files={project.name: digest(content)})
    with ZipFile(package, "w") as archive:
        archive.writestr(project.name, content)
        archive.writestr("project-package.json", json.dumps(manifest, ensure_ascii=False))
    return package


def test_export_streams_to_selected_directory_and_publishes_last(tmp_path, monkeypatch):
    from leak_risk_desktop import project_transfer as transfer
    assets = tmp_path / 'source.assets'
    assets.mkdir()
    payload = assets / '块数据.bin'
    payload.write_bytes(b'abc' * transfer.CHUNK_SIZE)
    source = tmp_path / 'source.json'
    doc = Workspace(workspace_id=uuid4().hex, name='目标在工程内', asset_root=str(assets))
    source.write_text(doc.model_dump_json(), encoding='utf-8')
    batch = tmp_path / 'source.internal_runs' / '.weather_batches'
    batch.mkdir(parents=True)
    ledger = batch / 'history.json'
    ledger.write_text(json.dumps({'spec': {'owner': doc.workspace_id}}), encoding='utf-8')
    target = assets / '已有项目包.wsrproject'
    project_package(source, target)
    previous = target.read_bytes()
    seen = []
    def progress(stage, value, total, detail):
        seen.append(value)
        if 0 < value < 100:
            assert target.read_bytes() == previous
            assert len(list(assets.glob('*.partial'))) == 1
        if value == 100:
            assert target.is_file() and not list(assets.glob('*.partial'))
    original_read = Path.read_bytes
    def guard(path):
        assert path != payload
        return original_read(path)
    monkeypatch.setattr(Path, 'read_bytes', guard)
    monkeypatch.setattr(transfer.tempfile, 'TemporaryDirectory', lambda **kw: pytest.fail('导出创建了解包目录'))
    transfer.export_project(source, target, overwrite=True, progress_callback=progress)
    assert seen == sorted(set(seen)) and seen[0] == 0 and seen[-1] == 100
    with ZipFile(target) as archive:
        assert not any(n.endswith(('.wsrproject', '.partial')) for n in archive.namelist())
        assert archive.read('source.internal_runs/.weather_batches/history.json') == ledger.read_bytes()
    imported = transfer.import_project(target, tmp_path / '重新导入')
    assert (imported.parent / 'source.assets' / payload.name).stat().st_size == payload.stat().st_size


def test_empty_asset_directory_survives_export_import_and_missing_directory_is_rejected(tmp_path):
    from leak_risk_desktop.project_transfer import export_project
    assets = tmp_path / 'source.assets'
    assets.mkdir()
    source = tmp_path / 'source.json'
    source.write_text(Workspace(workspace_id=uuid4().hex, name='尚无地图', asset_root=str(assets)).model_dump_json(),
                      encoding='utf-8')
    package = export_project(source, tmp_path / '完整项目.wsrproject')
    imported = import_project(package, tmp_path / '重开')
    session = WorkspaceSession()
    session.open(imported)
    assert Path(session.document.asset_root).is_dir()
    assert not list(Path(session.document.asset_root).iterdir())
    assets.rmdir()
    with pytest.raises(ValueError, match='目录缺失'):
        export_project(source, tmp_path / '缺失目录.wsrproject')


def test_new_package_excludes_prior_exports_and_preserves_other_attachments(tmp_path):
    from leak_risk_desktop.project_transfer import export_project
    assets = tmp_path / 'source.assets'
    assets.mkdir()
    source = tmp_path / 'source.json'
    source.write_text(Workspace(workspace_id=uuid4().hex, name='多次导出', asset_root=str(assets)).model_dump_json(),
                      encoding='utf-8')
    attachment = assets / '其他资料.wsrproject'
    attachment.write_bytes(b'not a project archive')
    old = export_project(source, assets / '第一份.wsrproject')
    old_bytes = old.read_bytes()
    new = export_project(source, tmp_path / '另一份.wsrproject')
    with ZipFile(new) as archive:
        assert 'source.assets/' + old.name not in archive.namelist()
        assert archive.read('source.assets/' + attachment.name) == attachment.read_bytes()
    assert old.read_bytes() == old_bytes


def test_export_disk_full_reports_actual_partial_and_preserves_previous(tmp_path, monkeypatch):
    from leak_risk_desktop import project_transfer as transfer
    source = saved_project(tmp_path / 'source.json', '空间不足')
    target = project_package(source, tmp_path / '旧包.wsrproject')
    before = target.read_bytes(), source.read_bytes()
    events = []
    failed_path = []
    def full(_fd):
        failed_path.extend(target.parent.glob('*.partial'))
        raise OSError(errno.ENOSPC, 'No space left on device')
    monkeypatch.setattr(transfer.os, 'fsync', full)
    with pytest.raises(OSError) as error:
        transfer.export_project(source, target, overwrite=True, progress_callback=lambda *args: events.append(args))
    assert len(failed_path) == 1 and not failed_path[0].exists()
    assert error.value.errno == errno.ENOSPC and error.value.filename == str(failed_path[0])
    assert str(failed_path[0]) in str(error.value)
    assert all(done < 100 for _, done, _, _ in events)
    assert (target.read_bytes(), source.read_bytes()) == before


def test_export_preserves_package_created_during_verification(tmp_path):
    from leak_risk_desktop.project_transfer import export_project
    source = saved_project(tmp_path / 'source.json', '并发发布')
    target = tmp_path / '目标.wsrproject'
    previous = []
    events = []
    def competing_export(stage, done, total, detail):
        events.append(done)
        if done == 99:
            project_package(source, target)
            previous.append(target.read_bytes())
    with pytest.raises(OSError):
        export_project(source, target, progress_callback=competing_export)
    assert events[-1] == 99 and target.read_bytes() == previous[0]
    assert not list(tmp_path.glob('*.partial'))


def wait_for_load(app, window):
    from PySide6.QtCore import QEventLoop, QTimer
    worker = window._project_load_worker
    if worker is not None:
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(15000, loop.quit)
        loop.exec(); app.processEvents()
    assert window._project_load_worker is None


def test_open_project_reports_real_stages_and_finishes_after_ui(tmp_path, app):
    current = saved_project(tmp_path / "current.json", "原项目")
    wanted = saved_project(tmp_path / "wanted.json", "新项目")
    window = TrialMainWindow(); window.session.open(current); window.reset_context()
    window.guard_leave = lambda: True
    try:
        assert window._begin_project_load("project", wanted)
        assert not window.open_button.isEnabled()
        wait_for_load(app, window)
        assert window.session.path == wanted.resolve()
        assert window.session.document.name == "新项目"
        assert window.project_load_step.text() == "加载完成"
        assert window.project_load_progress.maximum() == 4
        assert window.project_load_progress.value() == 4
        assert window.project_load_progress.format() == "100%"
        assert window.open_button.isEnabled()
    finally:
        window.deleteLater(); app.processEvents()


def test_import_package_reports_check_unpack_inventory_and_opens(tmp_path, app):
    current = saved_project(tmp_path / "current.json", "原项目")
    source = saved_project(tmp_path / "source.json", "包内项目")
    package = project_package(source, tmp_path / "source.wsrproject")
    target = tmp_path / "imports"
    window = TrialMainWindow(); window.session.open(current); window.reset_context()
    window.guard_leave = lambda: True
    stages = []
    try:
        original = window._update_project_load_progress
        def record(state):
            stages.append((state["text"], state["stage"], state.get("complete",False)))
            original(state)
        window._update_project_load_progress = record
        assert window._begin_project_load("package", package, target)
        wait_for_load(app, window)
        assert window.session.document.name == "包内项目"
        assert window.session.path.parent == (target / "包内项目").resolve()
        assert window._last_import_directory == (target / "包内项目").resolve()
        assert str(window._last_import_directory) in window.project_load_step.text()
        assert any(text.startswith("检查项目包") for text, _, _ in stages)
        assert any(text.startswith("解包") for text, _, _ in stages)
        assert any(text == "读取并核验基础资料、场景及结果" for text, _, _ in stages)
        assert [s for _,s,_ in stages]==sorted(s for _,s,_ in stages)
        assert stages[-1] == ("加载完成", 4, True)
    finally:
        window.deleteLater(); app.processEvents()


def test_import_progress_uses_actual_byte_counts(tmp_path):
    source = saved_project(tmp_path / "source.json", "字节进度")
    package = project_package(source, tmp_path / "source.wsrproject")
    events = []
    imported = import_project(package, tmp_path / "copy", progress_callback=lambda *args: events.append(args))
    assert imported.is_file()
    for stage in ("check_archive", "unpack"):
        measured = [(done, total) for name, done, total, _detail in events if name == stage]
        assert measured and measured[0][0] == 0
        assert measured[-1][1] > 0 and measured[-1][0] == measured[-1][1]
    assert any(name == "inventory" and done == total == 1 for name, done, total, _ in events)


def test_import_to_root_uses_metadata_name_and_never_overwrites(tmp_path):
    source = saved_project(tmp_path / "unrelated-file-name.json", "中文 项目")
    package = project_package(source, tmp_path / "copy.wsrproject")
    root = tmp_path / "带 空格" / "项目工作目录"
    first = import_project_to_root(package, root)
    second = import_project_to_root(package, root)
    assert first.parent == root / "中文 项目"
    assert second.parent == root / "中文 项目 (2)"
    assert json.loads(first.read_text(encoding="utf-8"))["workspace_id"] == json.loads(second.read_text(encoding="utf-8"))["workspace_id"]
    assert first.read_bytes() == second.read_bytes()


def test_broken_package_leaves_no_import_directory_or_staging(tmp_path):
    source = saved_project(tmp_path / "source.json", "不会残留")
    package = project_package(source, tmp_path / "broken.wsrproject")
    with ZipFile(package, "a") as archive:
        archive.writestr(source.name, b"changed")
    root = tmp_path / "imports"
    with pytest.raises(ValueError):
        import_project_to_root(package, root)
    assert not root.exists() or list(root.iterdir()) == []


def test_cancel_during_unpack_cleans_incomplete_directory(tmp_path):
    source = saved_project(tmp_path / "source.json", "取消不残留")
    package = project_package(source, tmp_path / "source.wsrproject")
    root = tmp_path / "imports"
    class Cancelled(Exception):
        pass
    def stop(stage, *_args):
        if stage == "unpack":
            raise Cancelled()
    with pytest.raises(Cancelled):
        import_project_to_root(package, root, progress_callback=stop)
    assert not root.exists() or list(root.iterdir()) == []


def test_import_location_preference_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    wanted = tmp_path / "用户 项目"; wanted.mkdir()
    assert write_import_root(wanted) == wanted.resolve()
    assert read_import_root() == wanted.resolve()


def test_import_button_uses_saved_root_without_folder_dialog(tmp_path, app, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    (tmp_path / "imports").mkdir(); root = write_import_root(tmp_path / "imports")
    package = tmp_path / "picked.wsrproject";package.write_bytes(b"placeholder")
    window = TrialMainWindow();calls=[]
    picker_calls = []
    def pick_package(*args, **kwargs):
        picker_calls.append((args, kwargs))
        return str(package), ""
    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick_package)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, **kwargs: pytest.fail("日常导入不应弹出文件夹选择"))
    monkeypatch.setattr(window, "_begin_project_load", lambda mode, source, destination=None: calls.append((mode,Path(source),Path(destination))) or True)
    try:
        window.import_project_package()
        assert calls == [("package", package, root)]
        assert Path(picker_calls[0][0][2]) == root
        assert str(root) in window.import_location_label.text()
    finally:
        window.deleteLater();app.processEvents()


def test_temporary_package_browsing_does_not_change_saved_import_root(tmp_path, app, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    (tmp_path / "默认导入 目录").mkdir(); root = write_import_root(tmp_path / "默认导入 目录")
    elsewhere = tmp_path / "临时浏览处"; elsewhere.mkdir()
    package = elsewhere / "picked.wsrproject"; package.write_bytes(b"placeholder")
    window = TrialMainWindow(); calls = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(package), ""))
    monkeypatch.setattr(window, "_begin_project_load", lambda *args: calls.append(args) or True)
    try:
        window.import_project_package()
        assert calls[0][2] == root
        assert read_import_root() == root
    finally:
        window.deleteLater(); app.processEvents()


def test_change_location_persists_and_updates_display(tmp_path, app, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    (tmp_path / "旧目录").mkdir(); old = write_import_root(tmp_path / "旧目录")
    wanted = tmp_path / "中文 新目录"; wanted.mkdir()
    window = TrialMainWindow()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, **kwargs: str(wanted))
    try:
        window.change_import_location()
        assert read_import_root() == wanted.resolve()
        assert str(wanted.resolve()) in window.import_location_label.text()
        window.deleteLater(); app.processEvents()
        reopened = TrialMainWindow()
        try:
            assert read_import_root() == wanted.resolve()
            assert str(wanted.resolve()) in reopened.import_location_label.text()
        finally:
            reopened.deleteLater(); app.processEvents()
    finally:
        if window is not None:
            window.deleteLater(); app.processEvents()


def test_open_location_uses_displayed_root_not_last_imported_project(tmp_path, app, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    (tmp_path / "项目 工作目录").mkdir(); root = write_import_root(tmp_path / "项目 工作目录")
    window = TrialMainWindow(); window._last_import_directory = root / "已导入项目"
    opened = []
    from leak_risk_desktop import trial_window
    monkeypatch.setattr(trial_window.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    try:
        window._refresh_import_location()
        window.open_import_location()
        assert opened == [root]
        assert str(root) in window.open_import_location_button.toolTip()
        assert "已导入项目" not in window.open_import_location_button.toolTip()
    finally:
        window.deleteLater(); app.processEvents()


def test_missing_saved_root_falls_back_to_current_project_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    missing = tmp_path / "已删除的目录"
    write_import_root(missing)
    project_dir = tmp_path / "当前项目目录"; project_dir.mkdir()
    project = project_dir / "current.json"; project.write_text("{}", encoding="utf-8")
    resolution = resolve_import_root(project)
    assert resolution.path == project_dir.resolve()
    assert resolution.notice and "目录不存在" in resolution.notice
    assert read_import_root(project) == project_dir.resolve()


def test_windows_acl_denial_stops_after_one_probe(tmp_path, monkeypatch):
    from leak_risk_desktop import project_locations
    from unittest.mock import Mock
    monkeypatch.setattr(project_locations.os, 'access', lambda *_: True)
    create = Mock(side_effect=PermissionError('ACL 拒绝'))
    monkeypatch.setattr(project_locations.os, 'open', create)
    assert 'ACL 拒绝' in project_locations._directory_problem(tmp_path)
    assert create.call_count == 1


def test_import_directory_probe_preserves_existing_file_on_collision(tmp_path, monkeypatch):
    from leak_risk_desktop import project_locations
    from uuid import UUID
    existing_id = UUID(int=1)
    existing = tmp_path / ('.wellstation-write-test-' + existing_id.hex)
    existing.write_bytes(b'keep')
    ids = iter((existing_id, UUID(int=2)))
    monkeypatch.setattr(project_locations, 'uuid4', lambda: next(ids))
    assert project_locations._directory_problem(tmp_path) is None
    assert list(tmp_path.iterdir()) == [existing] and existing.read_bytes() == b'keep'


def test_saved_file_path_is_rejected_and_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    unusable = tmp_path / "不是文件夹.txt"; unusable.write_text("x", encoding="utf-8")
    write_import_root(unusable)
    project_dir = tmp_path / "可用 项目目录"; project_dir.mkdir()
    resolution = resolve_import_root(project_dir / "current.json")
    assert resolution.path == project_dir.resolve()
    assert resolution.notice and "不是文件夹" in resolution.notice
    assert read_import_root(project_dir / "current.json") == project_dir.resolve()


def test_import_button_end_to_end_uses_root_once_and_opens_project(tmp_path, app, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    root_dir = tmp_path / "默认 项目目录"; root_dir.mkdir()
    root = write_import_root(root_dir)
    source_dir = tmp_path / "临时 浏览目录"; source_dir.mkdir()
    source = saved_project(source_dir / "source.json", "按钮导入项目")
    package = project_package(source, source_dir / "按钮导入.wsrproject")
    current = saved_project(tmp_path / "current.json", "当前项目")
    window = TrialMainWindow(); window.session.open(current); window.reset_context()
    window.guard_leave = lambda: True
    picker_directories = []
    def pick(*args, **kwargs):
        picker_directories.append(Path(args[2]))
        return str(package), ""
    monkeypatch.setattr(QFileDialog, "getOpenFileName", pick)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, **kwargs: pytest.fail("导入后不得再选择文件夹"))
    try:
        window.import_project_package(); wait_for_load(app, window)
        assert picker_directories == [root]
        assert window.session.document.name == "按钮导入项目"
        assert window.session.path.parent == root / "按钮导入项目"
        assert read_import_root() == root
        assert str(root) in window.import_location_label.text()
    finally:
        window.deleteLater(); app.processEvents()


def test_project_and_theme_switch_do_not_reset_import_root(tmp_path, app, monkeypatch):
    monkeypatch.setenv("WELLSTATIONRISK_SETTINGS_DIR", str(tmp_path / "settings"))
    root_dir = tmp_path / "中文 默认目录"; root_dir.mkdir()
    root = write_import_root(root_dir)
    first = saved_project(tmp_path / "first.json", "项目一")
    second = saved_project(tmp_path / "second.json", "项目二")
    window = TrialMainWindow(); window.session.open(first); window.reset_context()
    try:
        window.session.open(second); window.reset_context()
        window.theme_switch.setCurrentIndex(1 if window.theme_switch.currentIndex() == 0 else 0)
        app.processEvents()
        assert read_import_root(window.session.path) == root
        assert str(root) in window.import_location_label.text()
    finally:
        window.deleteLater(); app.processEvents()


def test_package_failure_keeps_current_project_and_restores_controls(tmp_path, app, monkeypatch):
    current = saved_project(tmp_path / "current.json", "仍在使用的项目")
    broken = tmp_path / "broken.wsrproject"; broken.write_bytes(b"not-a-zip")
    window = TrialMainWindow(); window.session.open(current); window.reset_context()
    window.guard_leave = lambda: True
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    try:
        assert window._begin_project_load("package", broken, tmp_path / "not-created")
        wait_for_load(app, window)
        assert window.session.path == current.resolve()
        assert window.session.document.name == "仍在使用的项目"
        assert window.project_load_progress.format() == "失败"
        assert "失败步骤" in warnings[0]
        assert window.open_button.isEnabled()
        assert not (tmp_path / "not-created").exists()
    finally:
        window.deleteLater(); app.processEvents()


def test_unsaved_cancel_stops_before_any_read_or_extract(tmp_path, app, monkeypatch):
    source = saved_project(tmp_path / "source.json", "不会读取")
    window = TrialMainWindow()
    monkeypatch.setattr(window, "guard_leave", lambda: False)
    try:
        assert window._begin_project_load("project", source) is False
        assert window._project_load_worker is None
        assert not window.project_load_panel.isVisible()
    finally:
        window.deleteLater(); app.processEvents()

