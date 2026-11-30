"""V80 commit boundary and retry attacks; no model solver or engineering data."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import hashlib
import sqlite3
import pytest
from PIL import Image
from modules.module1_basic_data.region_service import RegionAggregateService
from modules.module1_basic_data.region_repository import RegionRepository, migrate_save_operations
from modules.module1_basic_data.region_contracts import Calibration
from modules.module1_basic_data.repositories import M1Error


@pytest.fixture
def case(tmp_path):
    image=tmp_path/'source.png'; Image.new('RGB',(100,50),'navy').save(image)
    repo=RegionRepository(tmp_path/'region.sqlite')
    service=RegionAggregateService(repo,asset_root=tmp_path/'assets',owner_project_id='project-a')
    value=Calibration(region_name='测试区域',east_west_m=1000.,north_south_m=500.,north_up=True,
        coordinate_type='CGCS2000',control_pixel_u=50.,control_pixel_v=25.,control_longitude_deg=105.,
        control_latitude_deg=30.,quality_origin='development_synthetic')
    yield service,value,image
    repo.close()


def save(case,request='request-1'):
    s,c,p=case
    return s.create(c,p,actor='author',request_id=request)


def counts(s):
    return tuple(s.repository.db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
        for t in ('region_aggregates','region_members','region_edges','assets','region_save_operations'))


@pytest.mark.parametrize('persistent',[False,True])
def test_cleanup_failure_returns_verified_success_and_restart_unique(case,monkeypatch,caplog,persistent):
    s,c,p=case; original=Path.unlink; calls=[]
    def fail(path,*args,**kwargs):
        if path.suffix=='.pending' and (persistent or not calls):
            calls.append(str(path)); raise PermissionError('receipt cleanup fault')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'unlink',fail)
    a=save(case)
    assert counts(s)==(1,4,6,1,1)
    assert s._asset(a).read_bytes()==p.read_bytes()
    assert a.asset_sha256==hashlib.sha256(p.read_bytes()).hexdigest()
    assert 'cleanup deferred' in caplog.text
    assert save(case)==a
    with context_service(s) as restarted:
        assert restarted.recover_save('request-1')==a
        assert restarted.create(c,p,actor='author',request_id='request-1')==a
        assert counts(restarted)==(1,4,6,1,1)
    assert len(list(s.asset_root.rglob('*.png')))==1
    assert bool(list(s.asset_root.rglob('*.pending')))==persistent


@contextmanager
def context_service(s,owner=None):
    repo=RegionRepository(s.repository.path)
    try: yield RegionAggregateService(repo,asset_root=s.asset_root,owner_project_id=owner or s.owner)
    finally: repo.close()


def test_same_name_distinct_requests_remain_distinct(case):
    a=save(case,'one'); b=save(case,'two')
    assert a.aggregate_id!=b.aggregate_id
    assert counts(case[0])==(2,8,12,2,2)


def test_changed_payload_same_request_and_cross_project_rejected(case):
    s,c,p=case; a=save(case)
    with pytest.raises(M1Error): s.create(c.model_copy(update={'region_name':'篡改'}),p,actor='author',request_id='request-1')
    with context_service(s,'project-b') as other:
        with pytest.raises(M1Error): other.create(c,p,actor='author',request_id='request-1')
        assert other.list_regions()==()
    assert s.get(a.aggregate_id,1)==a and counts(s)==(1,4,6,1,1)


def test_concurrent_identical_request_one_commit(case):
    s,c,p=case; barrier=Barrier(2)
    def run():
        with context_service(s) as worker:
            barrier.wait(timeout=10)
            return worker.create(c,p,actor='author',request_id='parallel')
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(run); second=pool.submit(run)
        assert first.result(timeout=20)==second.result(timeout=20)
    assert counts(s)==(1,4,6,1,1)


@pytest.mark.parametrize('phase',['image','commit','ledger'])
def test_precommit_failure_leaves_no_business_or_image(case,monkeypatch,phase):
    s,c,p=case
    if phase=='image':
        original=Path.open
        def fail(path,*args,**kwargs):
            if path.suffix=='.part': raise PermissionError('image write fault')
            return original(path,*args,**kwargs)
        monkeypatch.setattr(Path,'open',fail)
    elif phase=='ledger':
        monkeypatch.setattr(s.repository,'_store_save_operation',lambda *a: (_ for _ in ()).throw(RuntimeError('ledger fault')))
    else:
        transaction=s.repository.transaction
        @contextmanager
        def fail_commit():
            with transaction():
                yield s.repository
                raise RuntimeError('commit failed before COMMIT')
        monkeypatch.setattr(s.repository,'transaction',fail_commit)
    with pytest.raises((OSError,RuntimeError,M1Error)): save(case)
    assert counts(s)==(0,0,0,0,0)
    assert not list(s.asset_root.rglob('*.*'))


def test_lost_commit_acknowledgement_recovers_success(case,monkeypatch):
    s,_,_=case; transaction=s.repository.transaction
    @contextmanager
    def lost_ack():
        with transaction(): yield s.repository
        raise OSError('commit succeeded but response was lost')
    monkeypatch.setattr(s.repository,'transaction',lost_ack)
    result=save(case)
    assert s.get(result.aggregate_id,1)==result and counts(s)==(1,4,6,1,1)


@pytest.mark.parametrize('damage',['image','member','edge','receipt'])
def test_postcommit_inconsistent_data_never_success_or_recreated(case,monkeypatch,damage):
    s,_,_=case; transaction=s.repository.transaction
    @contextmanager
    def corrupt_after_commit():
        with transaction(): yield s.repository
        a=s.list_regions()[0]
        if damage=='image': (s.asset_root/a.asset_path).write_bytes(b'corrupt')
        else:
            db=s.repository.db; db.set_authorizer(None)
            # Deliberate physical-store corruption, beyond supported writes.
            if damage=='receipt':
                db.execute('DROP TRIGGER region_save_update')
                db.execute("UPDATE region_save_operations SET sha256='wrong'")
            else:
                table='region_members' if damage=='member' else 'region_edges'
                db.execute(f'DROP TRIGGER guard_{table}_delete')
                db.execute('PRAGMA foreign_keys=OFF')
                db.execute(f'DELETE FROM {table}')
    monkeypatch.setattr(s.repository,'transaction',corrupt_after_commit)
    with pytest.raises(M1Error) as error: save(case)
    assert error.value.code=='save_status_unconfirmed'
    assert s.repository.db.execute('SELECT count(*) FROM region_aggregates').fetchone()[0]==1
    assert len(list(s.asset_root.rglob('*.pending')))==1
    with pytest.raises((M1Error,ValueError)): s.recover_save('request-1')


def test_unknown_commit_status_preserves_files_until_recovery(case,monkeypatch):
    s,_,_=case; transaction=s.repository.transaction
    @contextmanager
    def lost_ack():
        with transaction(): yield s.repository
        raise OSError('lost acknowledgement')
    monkeypatch.setattr(s.repository,'transaction',lost_ack)
    real=RegionRepository.save_operation
    def unavailable(repo,request):
        if repo is not s.repository: raise OSError('recovery read unavailable')
        return real(repo,request)
    monkeypatch.setattr(RegionRepository,'save_operation',unavailable)
    with pytest.raises(M1Error) as error: save(case)
    assert error.value.code=='save_status_unconfirmed' and counts(s)==(1,4,6,1,1)
    assert len(list(s.asset_root.rglob('*.png')))==1
    monkeypatch.setattr(RegionRepository,'save_operation',real)
    with context_service(s) as restarted:
        assert restarted.recover_save('request-1').aggregate_id==s.list_regions()[0].aggregate_id
        assert counts(restarted)==(1,4,6,1,1)


def test_update_replay_uses_original_expected_etag(case):
    s,c,p=case; a=save(case)
    c=c.model_copy(update={'region_name':'更新区域'})
    b=s.update(a.aggregate_id,1,c,p,actor='author',expected_etag=a.etag,request_id='update')
    assert s.update(a.aggregate_id,1,c,p,actor='author',expected_etag=a.etag,request_id='update')==b
    assert counts(s)==(1,4,6,2,2)


def test_migration_idempotent_and_direct_ledger_writes_blocked(case):
    s,_,_=case; a=save(case)
    before=s.repository.db.execute('SELECT document FROM region_aggregates').fetchall()
    migrate_save_operations(s.repository.path); migrate_save_operations(s.repository.path)
    assert s.repository.db.execute('SELECT document FROM region_aggregates').fetchall()==before
    with sqlite3.connect(s.repository.path) as raw:
        for sql in ('DELETE FROM region_save_operations','UPDATE region_save_operations SET owner=\'other\'',
                    "INSERT INTO region_save_intents VALUES('p','s','r','h')"):
            with pytest.raises(sqlite3.DatabaseError): raw.execute(sql)
    assert s.recover_save('request-1')==a


def test_additive_migration_failure_is_atomic_and_retryable(tmp_path,monkeypatch):
    from modules.module1_basic_data.region_repository import migrate_region_extension
    path=tmp_path/'legacy.sqlite'; migrate_region_extension(path)
    real=sqlite3.connect
    class FaultConnection(sqlite3.Connection):
        def execute(self,sql,*args,**kwargs):
            if sql.startswith('CREATE TRIGGER region_save_update'):
                raise sqlite3.OperationalError('injected DDL failure')
            return super().execute(sql,*args,**kwargs)
    def connect(*args,**kwargs): return real(*args,**kwargs,factory=FaultConnection)
    monkeypatch.setattr(sqlite3,'connect',connect)
    with pytest.raises(sqlite3.OperationalError): migrate_save_operations(path)
    with real(path) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'region_save_%'").fetchone()
        assert db.execute('SELECT version FROM region_extension').fetchall()==[(1,)]
    assert list(tmp_path.glob('*.pre_save_operations_*.sqlite'))
    monkeypatch.setattr(sqlite3,'connect',real)
    migrate_save_operations(path); migrate_save_operations(path)
    with RegionRepository(path).db as db:
        assert db.execute('SELECT count(*) FROM region_save_operations').fetchone()[0]==0
