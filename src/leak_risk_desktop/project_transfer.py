"""Checked, atomic project ZIP export/import; no model execution."""
from __future__ import annotations
import errno
import hashlib
import json
from copy import copy
from pathlib import Path, PurePosixPath
import os
import shutil
import sqlite3
import tempfile
import re
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED
from common.windows_io import io_path

from .workspace import WorkspaceSession, digest, publish_new_file
from .project_paths import checked_file, local_path, historical_map_path

PACKAGE_VERSION = 'wellstation_project_package_v1'
CHUNK_SIZE = 1024 * 1024


def _report_progress(callback, stage, completed=0, total=None, detail=''):
    if callback is not None:
        callback(stage, completed, total, detail)


def inventory(project, *, include_results=True, progress_callback=None, runs=None, export_destination=None):
    """Return exact files and portable index after collecting all blockers."""
    project = Path(project).resolve()
    _report_progress(progress_callback, 'inventory', 0, None, '读取项目主文件')
    session = WorkspaceSession(); session.open(project, readonly=True)
    doc = session.document
    data = doc.model_dump(mode='json')
    files = {}; problems = []

    def package_output(path):
        if export_destination is None:
            return False
        if re.fullmatch(r'.+\.wsrproject\.[0-9a-f]{32}\.partial', path.name, re.I):
            return True
        if path.suffix.lower() != '.wsrproject':
            return False
        if path == export_destination:
            return True
        # A previous export may be under a different name or in another
        # project subfolder. Keep unrelated attachments even with this suffix.
        try:
            with ZipFile(path) as archive:
                previous = json.loads(archive.read('project-package.json'))
            return isinstance(previous, dict) and previous.get('format') == PACKAGE_VERSION
        except (BadZipFile, KeyError, ValueError):
            return False


    def add(path, target, expected=None, label='项目资料'):
        try:
            source = checked_file(path, expected, label)
            if source.is_symlink():
                raise ValueError(f'{label}不能使用符号链接：{source}')
            name = PurePosixPath(target).as_posix()
            if name in files and files[name] != source:
                raise ValueError(f'配套文件目标冲突：{name}')
            files[name] = source
            return name
        except (OSError, ValueError) as exc:
            problems.append(str(exc)); return target

    if data['m1_database']:
        data['m1_database'] = add(data['m1_database'], project.stem+'.m1.sqlite', label='基础资料数据库')
        try:
            from modules.module1_basic_data.region_repository import RegionRepository
            repo = RegionRepository(doc.m1_database, readonly=True)
            try:
                rows = repo.db.execute('SELECT id,version FROM region_aggregates WHERE owner=?', (doc.workspace_id,)).fetchall()
                for rid, version in rows:
                    region = repo.aggregate(doc.workspace_id, rid, version)
                    if region.asset_path:
                        target = project.stem+'.assets/'+region.asset_path.replace('\\', '/')
                        add(local_path(region.asset_path, doc.asset_root), target, region.asset_sha256, '区域地图')
            finally:
                repo.close()
        except (OSError, ValueError, sqlite3.Error, TypeError) as exc:
            problems.append('基础资料检查：'+str(exc))
        # A live WAL is not silently omitted from a byte-copy package.
        wal = Path(str(doc.m1_database)+'-wal')
        if wal.exists() and wal.stat().st_size:
            problems.append('基础资料数据库仍有未合并写入，请关闭其他打开本项目的软件后再导出。')
    if doc.asset_root:
        root = Path(doc.asset_root)
        if not root.is_dir():
            problems.append(f'地图及基础资料目录缺失：{root}')
        else:
            for path in root.rglob('*'):
                if path.is_file() and not package_output(path):
                    add(path, project.stem+'.assets/'+path.relative_to(root).as_posix())
        data['asset_root'] = project.stem+'.assets'

    from .trial_workspace import TrialScenarioWorkspace
    api = TrialScenarioWorkspace(session)
    for ref in data['scenario_refs']:
        try:
            original = next(r for r in doc.scenario_refs if r.artifact_id == ref['artifact_id'])
            if original.artifact_id.startswith('ui-m4-'):
                from .fire_adapter import FireSceneStore
                FireSceneStore(session).load(original)
                ref['path'] = add(original.path, project.stem+'.scenarios/'+Path(original.path).name, original.sha256, '火灾场景输入快照')
                continue
            item = api.load(original)
            ref['path'] = add(original.path, project.stem+'.scenarios/'+Path(original.path).name, original.sha256, '场景引用')
            add(item.native.path, project.stem+'.scenarios/'+Path(item.native.path).name, item.native.sha256, '场景输入快照')
            if item.document.publication and item.document.publication.bundle_file:
                pub = item.document.publication
                add(pub.bundle_file, project.stem+'.dependencies/publications/'+Path(pub.bundle_file).name, label='场景采用发布资料')
        except (OSError, ValueError, TypeError) as exc:
            problems.append('场景资料检查：'+str(exc))
    for pub in data['publications']:
        if pub.get('bundle_file'):
            pub['bundle_file'] = add(pub['bundle_file'], project.stem+'.dependencies/publications/'+Path(pub['bundle_file']).name, label='发布资料')

    for ref in data['result_refs']:
        if not include_results:
            continue
        from .result_index import ResultReference, inspect_reference
        registered = next(r for r in doc.result_refs if r.artifact_id == ref['artifact_id'])
        if isinstance(registered, ResultReference):
            inspection = inspect_reference(doc, registered)
            if inspection.capability == 'unavailable':
                problems.append('登记结果无法完整核验：'+'；'.join(inspection.reasons))
        target = project.stem+'.dependencies/results/'+ref['artifact_id']
        ref['path'] = add(ref['path'], target+'/'+Path(ref['path']).name, ref['sha256'], '登记结果')
        for key in ('input_file', 'source_result', 'manifest'):
            if ref.get(key):
                item = ref[key]
                source_path=Path(item['path'])
                item['path'] = add(source_path, target+('/' if key=='manifest' else '/'+key+'/')+source_path.name, item['sha256'], '登记结果依赖')
                if key=='manifest':
                    try:
                        manifest=json.loads(source_path.read_text(encoding='utf-8'))
                        for name, fingerprint in manifest['files'].items():
                            if Path(name).name != name: raise ValueError('结果导出清单路径不合法')
                            add(source_path.parent/name,target+'/'+name,fingerprint,'结果图表依赖')
                    except (ValueError,OSError,KeyError) as exc:problems.append(str(exc))
    if not include_results:
        data['result_refs'] = []

    if include_results:
        from .trial_service import TrialRuns, ACTIVE, SCHEDULED
        runs = TrialRuns(project) if runs is None else runs
        if runs.path != project or runs.owner != doc.workspace_id:
            raise ValueError('结果核验会话不属于当前项目。')
        logical_root = runs.root
        storage_root = io_path(logical_root, child_room=128)
        if storage_root != logical_root:
            # Keep SQLite's normal project URI and the UI's active-task identity.
            # Only the inventory reader needs extended paths to immutable files.
            runs = copy(runs)
            runs.root = storage_root
        for task, request, state in runs.list():
            try:
                if state['status'] in ('queued','running','unavailable'):
                    raise ValueError(f"{request.get('metadata',{}).get('name',task)}：{state.get('message','尚未完成')}")
                if str(logical_root/task) in ACTIVE | SCHEDULED:
                    raise ValueError('计算正在运行，请等待结束后导出。')
                reference = request.get('metadata', {}).get('native_reference')
                if reference:
                    from .workspace import ArtifactRef
                    local_ref = dict(reference)
                    token = reference['artifact_id'].removeprefix('ui-m2-')
                    local_ref['path'] = str(project.with_suffix('.scenarios')/(token+'.reference.json'))
                    item = api._read(ArtifactRef.model_validate(local_ref))
                    add(local_ref['path'], project.stem+'.scenarios/'+Path(local_ref['path']).name, reference['sha256'], '历史场景引用')
                    add(item.native.path, project.stem+'.scenarios/'+Path(item.native.path).name, item.native.sha256, '历史输入快照')
                if request.get('metadata',{}).get('map_binding'):
                    historical_map_path(session, request)
                task_folder = runs.root/task
                for path in task_folder.rglob('*'):
                    if path.is_file() and not package_output(path):
                        add(path, project.stem+'.internal_runs/'+task+'/'+path.relative_to(task_folder).as_posix())
            except (ValueError, OSError, TypeError, KeyError) as exc:
                problems.append('计算结果检查：'+str(exc))
        # Preserve existing batch records even in releases with new batch runs disabled.
        # The OS concurrency lock is deliberately not transferred.
        from .weather_batch import batch_directory
        for path in batch_directory(runs).glob('*.json'):
            ledger=json.loads(path.read_text(encoding='utf-8'))
            if ledger.get('spec',{}).get('owner')!=doc.workspace_id:raise ValueError('气象批算项目归属不一致。')
            add(path,project.stem+'.internal_runs/.weather_batches/'+path.name)

    from .fire_drafts import SUFFIX,validate_drafts
    draft=project.with_suffix(SUFFIX)
    if draft.exists():validate_drafts(json.loads(draft.read_text(encoding='utf-8')),doc.workspace_id)
    from .risk_workspace import SUFFIX as RISK_SUFFIX,validate_editor
    risk_draft=project.with_suffix(RISK_SUFFIX)
    if risk_draft.exists():validate_editor(json.loads(risk_draft.read_text(encoding='utf-8')),doc.workspace_id)
    for suffix in ('.m6-view.json',SUFFIX,RISK_SUFFIX):
        companion = project.with_suffix(suffix)
        if companion.exists(): add(companion, companion.name)
    if problems:
        raise ValueError('项目配套资料不完整，未生成完整项目包：\n'+'\n'.join(dict.fromkeys(problems)))
    _report_progress(progress_callback, 'inventory', 1, 1, '基础资料、场景及结果索引已核验')
    return data, files


def _file_stamp(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _write_error(exc, path):
    if exc.errno == errno.ENOSPC or getattr(exc, 'winerror', None) in (39, 112):
        return OSError(errno.ENOSPC, f'磁盘 {path.anchor} 空间不足，实际写入路径：{path}。原包保留。', str(path))
    return OSError(f'项目包未导出，原包保留。操作路径：{path}。原因：{exc}')


def export_project(project, destination, *, include_results=True, overwrite=False, editor_state=None, risk_editor_state=None,
                   progress_callback=None):
    project, destination = Path(project).resolve(), Path(destination).resolve()
    if destination.exists() and not overwrite: raise ValueError('项目包已存在，请确认覆盖或选择新文件名。')
    if destination == project:
        raise ValueError('导出目标与项目主文件相同。')
    project_stamp = _file_stamp(project)
    _report_progress(progress_callback, 'export', 0, 100, '核验工程资料及计算结果')
    data, files = inventory(project, include_results=include_results, export_destination=destination)
    if destination in files.values():
        raise ValueError('导出目标与工程配套文件相同。')
    from .fire_drafts import SUFFIX,validate_drafts
    draft_name=project.with_suffix(SUFFIX).name
    draft_bytes=None
    from .risk_workspace import SUFFIX as RISK_SUFFIX,validate_editor
    risk_name=project.with_suffix(RISK_SUFFIX).name;risk_bytes=None
    if risk_editor_state is not None:
        validate_editor(risk_editor_state,data['workspace_id'])
        if not include_results and any(r.get('rows') for r in risk_editor_state['regions'].values()):
            raise ValueError('风险设置引用了后果结果，请导出包含结果的完整项目包。')
        risk_bytes=json.dumps(risk_editor_state,ensure_ascii=False,allow_nan=False).encode('utf-8')
        files.pop(risk_name,None)
    if editor_state is not None:
        validate_drafts(editor_state,data['workspace_id'])
        if not include_results and editor_state['models'].get('steady_vce',{}).get('linked_task'):
            raise ValueError('编辑草稿引用了扩散结果，请导出包含结果的完整项目包。')
        draft_bytes=json.dumps(editor_state,ensure_ascii=False,allow_nan=False).encode('utf-8')
        files.pop(draft_name,None)
    index = (json.dumps(data, ensure_ascii=False, indent=2)+'\n').encode('utf-8')
    hashes = {project.name: digest(index)}
    stamps = {name: _file_stamp(source) for name, source in files.items()}
    total = sum(stamp[1] for stamp in stamps.values())
    temporary = destination.with_name(destination.name+'.'+uuid4().hex+'.partial')
    owned = False
    writing_to = temporary
    last_percent = 0

    def progress(percent, detail):
        nonlocal last_percent
        if percent != last_percent:
            last_percent = percent
            _report_progress(progress_callback, 'export', percent, 100, detail)

    def checking(stage, completed, expected, detail):
        progress(75 + 23 * completed // max(expected, 1), '校验包内文件：' + detail)

    try:
        with temporary.open('xb') as raw:
            owned = True
            with ZipFile(raw, 'w', ZIP_DEFLATED, compresslevel=4, allowZip64=True) as archive:
                archive.writestr(project.name, index)
                for name, content in ((risk_name, risk_bytes), (draft_name, draft_bytes)):
                    if content is not None:
                        archive.writestr(name, content)
                        hashes[name] = digest(content)
                written = 0
                for name, source in files.items():
                    checksum = hashlib.sha256()
                    with source.open('rb') as reader, archive.open(name, 'w', force_zip64=True) as member:
                        while chunk := reader.read(CHUNK_SIZE):
                            member.write(chunk)
                            checksum.update(chunk)
                            written += len(chunk)
                            progress(min(74, 1 + 73 * written // max(total, 1)), '写入项目包：' + name)
                    hashes[name] = checksum.hexdigest()
                manifest = dict(format=PACKAGE_VERSION, project=project.name, workspace_id=data['workspace_id'],
                                includes_results=include_results, files=hashes)
                if data.get('asset_root') and not any(
                    name.startswith(data['asset_root'] + '/') for name in hashes
                ):
                    # Directories have no hashed bytes. Record the valid M1
                    # storage directory so it can be recreated on import.
                    manifest['empty_asset_root'] = data['asset_root']
                archive.writestr('project-package.json', json.dumps(manifest, ensure_ascii=False, indent=2))
            raw.flush()
            os.fsync(raw.fileno())
        if check_archive(temporary, progress_callback=checking) != manifest:
            raise ValueError('项目包清单与写入清单不一致。')
        if project_stamp != _file_stamp(project) or any(_file_stamp(files[n]) != stamp for n, stamp in stamps.items()):
            raise ValueError('工程文件在导出期间发生变化，请保存后重试。')
        progress(99, '发布已校验项目包')
        writing_to = destination
        if overwrite:
            os.replace(temporary, destination)
        else:
            publish_new_file(temporary, destination)
    except OSError as exc:
        path = Path(exc.filename) if exc.filename and writing_to == temporary else writing_to
        raise _write_error(exc, path) from exc
    except (ValueError, BadZipFile) as exc:
        raise ValueError(f'新项目包未通过完整性检查，原包保留。原因：{exc}') from exc
    finally:
        if owned:
            temporary.unlink(missing_ok=True)
    progress(100, '项目包已校验并保存')
    return destination


def check_archive(package, *, progress_callback=None):
    with ZipFile(package) as archive:
        names = archive.namelist()
        if len(names) != len(set(n.casefold() for n in names)):
            raise ValueError('项目包存在重复或冲突文件名。')
        manifest_bytes = archive.read('project-package.json')
        manifest = json.loads(manifest_bytes)
        if manifest.get('format') != PACKAGE_VERSION:
            raise ValueError('不支持此项目包格式。')
        if set(names) != set(manifest['files']) | {'project-package.json'}:
            raise ValueError('项目包文件清单不一致。')
        expected_bytes = sum(archive.getinfo(name).file_size for name in manifest['files'])
        checked_bytes = 0
        _report_progress(progress_callback, 'check_archive', checked_bytes, expected_bytes, '检查项目包文件')
        project_bytes = None
        for name, expected in manifest['files'].items():
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name or not path.parts:
                raise ValueError('项目包包含非法文件路径。')
            if name == manifest['project']:
                project_bytes = archive.read(name)
                checksum = digest(project_bytes)
            else:
                with archive.open(name) as reader:
                    checksum = hashlib.file_digest(reader, 'sha256').hexdigest()
            if checksum != expected:
                raise ValueError('项目包文件缺失或内容已改变：'+name)
            checked_bytes += archive.getinfo(name).file_size
            _report_progress(progress_callback, 'check_archive', checked_bytes, expected_bytes, name)
        if manifest['project'] not in manifest['files'] or len(PurePosixPath(manifest['project']).parts) != 1:
            raise ValueError('项目包主文件路径不合法。')
        document = json.loads(project_bytes if project_bytes is not None else archive.read(manifest['project']))
        if document['workspace_id'] != manifest['workspace_id']:
            raise ValueError('项目包身份与主文件不一致。')
        empty_assets = manifest.get('empty_asset_root')
        if 'empty_asset_root' in manifest and (
            empty_assets != PurePosixPath(manifest['project']).stem + '.assets'
            or empty_assets != document.get('asset_root')
            or any(n == empty_assets or n.startswith(empty_assets + '/') for n in manifest['files'])
        ):
            raise ValueError('项目包空地图资料目录与项目索引不一致。')
        # Verify the rewritten index against the actual ZIP members, without extracting them.
        def check_references(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in ('path', 'm1_database', 'asset_root', 'bundle_file') and child:
                        if Path(child).is_absolute() or ':' in child or '..' in PurePosixPath(child).parts:
                            raise ValueError('项目包仍含外部文件依赖：' + key)
                        if key == 'asset_root':
                            if child != empty_assets and not any(n.startswith(child.rstrip('/') + '/') for n in manifest['files']):
                                raise ValueError('项目包缺少地图资料目录：' + child)
                        elif child not in manifest['files']:
                            raise ValueError('项目包缺少引用文件：' + child)
                        elif key == 'path' and value.get('sha256') and value['sha256'] != manifest['files'][child]:
                            raise ValueError('项目包引用文件哈希不一致：' + child)
                    check_references(child)
            elif isinstance(value, list):
                for child in value: check_references(child)
        check_references(document)
        return manifest


def _safe_project_folder_name(value):
    """Return a Windows-safe display folder name without changing project identity."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value or '')).strip(' .')
    if not name:
        name = '导入项目'
    if name.upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:
        name += '_项目'
    return name[:80].rstrip(' .') or '导入项目'


def _unique_import_destination(root, project_name):
    root = Path(root).resolve()
    if root.exists() and not root.is_dir():
        raise OSError(f'导入位置不是文件夹：{root}')
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f'无法创建导入位置：{root}。请使用“更改位置”选择可写文件夹。原因：{exc}') from exc
    base = _safe_project_folder_name(project_name)
    destination = root / base
    number = 2
    while destination.exists():
        destination = root / f'{base} ({number})'
        number += 1
    return destination


def _package_project_name(package, manifest):
    with ZipFile(package) as archive:
        try:
            document = json.loads(archive.read(manifest['project']))
        except (KeyError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f'项目包主文件无法读取：{exc}') from exc
    return document.get('name') or Path(manifest['project']).stem


def _import_checked_project(package, destination, manifest, *, progress_callback=None):
    destination = Path(destination).resolve()
    if destination.exists(): raise ValueError('导入目录已存在，请选择新目录；不会覆盖原项目。')
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix='.i', dir=destination.parent))
    except OSError as exc:
        raise OSError(f'导入位置不可写或可用空间不足：{destination.parent}。请使用“更改位置”后重试。原因：{exc}') from exc
    try:
        with ZipFile(package) as archive:
            total_bytes = sum(archive.getinfo(name).file_size for name in manifest['files'])
            written_bytes = 0
            _report_progress(progress_callback, 'unpack', written_bytes, total_bytes, '准备解包')
            for name in manifest['files']:
                target = io_path(stage / name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as member, target.open('xb') as stream:
                    shutil.copyfileobj(member, stream, CHUNK_SIZE)
                written_bytes += archive.getinfo(name).file_size
                _report_progress(progress_callback, 'unpack', written_bytes, total_bytes, name)
        project = stage / manifest['project']
        if manifest.get('empty_asset_root'):
            (stage / manifest['empty_asset_root']).mkdir()
        inventory(project, include_results=manifest['includes_results'], progress_callback=progress_callback)
        try:
            stage.rename(destination)
        except OSError as exc:
            raise OSError(f'无法发布已校验项目到 {destination}；原项目包未改变。请检查目录权限、占用及磁盘空间。原因：{exc}') from exc
        return destination / manifest['project']
    finally:
        if stage.exists(): shutil.rmtree(io_path(stage, child_room=128))


def import_project(package, destination, *, progress_callback=None):
    """Import to an exact new directory (legacy/public API)."""
    manifest = check_archive(package, progress_callback=progress_callback)
    return _import_checked_project(package, destination, manifest, progress_callback=progress_callback)


def import_project_to_root(package, root, *, progress_callback=None):
    """Validate once, derive a unique project-name folder, then import atomically."""
    package = Path(package).resolve()
    manifest = check_archive(package, progress_callback=progress_callback)
    destination = _unique_import_destination(root, _package_project_name(package, manifest))
    return _import_checked_project(package, destination, manifest, progress_callback=progress_callback)


def recover_from_folder(project, original_folder, destination):
    """Explicit user-selected companion directory; identity/hash gates still apply."""
    project = Path(project).resolve()
    document = json.loads(project.read_text(encoding='utf-8'))
    original = Path(original_folder).resolve()/project.name
    checked_file(original, label='所选原项目主文件')
    old = json.loads(original.read_text(encoding='utf-8'))
    if document['workspace_id'] != old['workspace_id'] or document.get('scenario_refs') != old.get('scenario_refs'):
        raise ValueError('所选原项目与待恢复项目身份或场景修订不一致，未重新绑定。')
    with tempfile.TemporaryDirectory(prefix='project-recovery-') as folder:
        package = export_project(original, Path(folder)/'recovery.wsrproject')
        recovered = import_project(package, destination)
        backup = recovered.with_name(recovered.name+'.before-migration.bak')
        shutil.copy2(project, backup)
        return recovered
