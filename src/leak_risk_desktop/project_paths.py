"""Project-location paths; immutable engineering payloads are never rewritten."""
from pathlib import Path
import hashlib
import json
import sqlite3


def checked_file(path, expected=None, label='项目资料'):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError(f'{label}缺失：{path}。请定位原项目配套目录，或重新导入完整项目包。')
    if expected and hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f'{label}内容校验不一致：{path.name}。请使用当前项目的原始配套文件。')
    return path


def local_path(value, base):
    path = Path(value)
    if path.is_absolute():
        return path
    target = (Path(base) / path).resolve()
    if not target.is_relative_to(Path(base).resolve()):
        raise ValueError('项目相对路径超出配套目录。请重新导入完整项目包。')
    return target


def workspace_paths(data, project):
    """Normalize only outer path fields before strict model validation.

    For legacy projects the database records prove project ownership and each
    scene's registered hash proves identity. Never search for a same-name file.
    Local project companions take priority even when the old drive still exists.
    """
    project = Path(project).resolve()
    data = json.loads(json.dumps(data))
    old_database = data.get('m1_database')
    old_root = None
    if old_database and Path(old_database).is_absolute():
        old = Path(old_database)
        if old.name == project.stem + '.m1.sqlite' and old.parent != project.parent:
            old_root = old.parent

    def resolve(value, expected=None, label='项目资料'):
        if value is None:
            return None
        original = Path(value)
        target = local_path(value, project.parent)
        if old_root and original.is_absolute() and original.is_relative_to(old_root):
            target = project.parent / original.relative_to(old_root)
            if expected:
                checked_file(target, expected, label)
        return str(target.resolve())

    data['m1_database'] = resolve(old_database, label='基础资料数据库')
    data['asset_root'] = resolve(data.get('asset_root'), label='地图资料目录')
    if old_root:
        database = checked_file(data['m1_database'], label='基础资料数据库')
        with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
            owners = {r[0] for r in db.execute('SELECT DISTINCT owner FROM region_aggregates')}
        if data['workspace_id'] not in owners:
            raise ValueError('基础资料数据库与当前项目身份不匹配，未重新关联。请重新导入完整项目包。')
    for ref in data.get('publications', []):
        ref['bundle_file'] = resolve(ref.get('bundle_file'), label='发布资料')
    for collection in ('scenario_refs', 'result_refs'):
        for ref in data.get(collection, []):
            ref['path'] = resolve(ref['path'], ref['sha256'], '场景资料' if collection == 'scenario_refs' else '结果资料')
            for key in ('input_file', 'source_result', 'manifest'):
                if ref.get(key):
                    item = ref[key]
                    item['path'] = resolve(item['path'], item['sha256'], '结果依赖资料')
    return data


def portable_workspace(data, project):
    data = json.loads(json.dumps(data))
    base = Path(project).resolve().parent
    def relative(value):
        if value is None:
            return None
        path = Path(value).resolve()
        return path.relative_to(base).as_posix() if path.is_relative_to(base) else str(path)
    for key in ('m1_database', 'asset_root'):
        data[key] = relative(data.get(key))
    for ref in data.get('publications', []):
        ref['bundle_file'] = relative(ref.get('bundle_file'))
    for collection in ('scenario_refs', 'result_refs'):
        for ref in data.get(collection, []):
            ref['path'] = relative(ref['path'])
            for key in ('input_file', 'source_result', 'manifest'):
                if ref.get(key):
                    ref[key]['path'] = relative(ref[key]['path'])
    return data


def native_scenario_path(reference_path, item):
    """Exact immutable sibling, verified against the saved token and hash."""
    reference = Path(reference_path)
    token = item.native.artifact_id
    expected_name = token + '.' + item.kind + '.json'
    if reference.name != token + '.reference.json':
        raise ValueError('场景引用文件与输入快照身份不匹配。')
    if Path(item.native.path).name != expected_name:
        raise ValueError('场景原始文件名称与保存身份不匹配。')
    # ScenarioWorkspace performs the fingerprint check immediately after this
    # resolution, retaining the existing machine-readable integrity error code.
    return checked_file(reference.parent / expected_name, label='场景输入快照')


def historical_map_path(session, request):
    """Locate by the recorded region/version, then check its recorded digest."""
    binding = request.get('metadata', {}).get('map_binding')
    if not binding:
        return None
    from modules.module1_basic_data.region_repository import RegionRepository
    rid, version = request.get('metadata', {}).get('region_id'), request.get('metadata', {}).get('region_version')
    for record in request.get('metadata', {}).get('source_records', []):
        if record.get('source_type') == 'm1_region_selection':
            rid, version = record['record_id'], int(record['version'])
    if not rid or not version:
        raise ValueError('历史底图缺少区域及版本关联，不能重新绑定。')
    repo = RegionRepository(session.document.m1_database, readonly=True)
    try:
        region = repo.aggregate(session.document.workspace_id, rid, int(version))
    finally:
        repo.close()
    if region.asset_sha256 != binding['sha256']:
        raise ValueError('历史结果底图与基础资料版本不一致，未重新关联。')
    path = local_path(region.asset_path, session.document.asset_root)
    return checked_file(path, binding['sha256'], '历史计算底图')
