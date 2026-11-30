"""Atomic region tests: software fixtures, not engineering approval evidence."""
from pathlib import Path
import sqlite3
import pytest
from PIL import Image
from module1_support import publish, source_data
from modules.module1_basic_data import Module1Service, SQLiteRepository
from modules.module1_basic_data.contracts import RecordRef, canonical
from modules.module1_basic_data.repositories import M1Error
from modules.module1_basic_data.region_repository import RegionRepository, migrate_region_extension
from modules.module1_basic_data.region_service import RegionAggregateService
from modules.module1_basic_data.region_contracts import Calibration, StationInput, RegionAggregate

@pytest.fixture
def setup(tmp_path):
    p=tmp_path/'map.png'; Image.new('RGB',(100,50),'navy').save(p)
    repo=RegionRepository(tmp_path/'data.sqlite')
    service=RegionAggregateService(repo,asset_root=tmp_path/'assets',owner_project_id='workspace-a')
    cal=Calibration(region_name='区域一',east_west_m=1000.,north_south_m=500.,north_up=True,coordinate_type='CGCS2000',control_pixel_u=50.,control_pixel_v=25.,control_longitude_deg=105.,control_latitude_deg=30.,quality_origin='engineering_observed')
    yield service,cal,p
    repo.close()

def create(s,c,p): return s.create(c,p,actor='author')
def reviewed(s,a,*,synthetic=False):
    data=source_data()
    if not synthetic: data.update(source_type='report',quality_origin='engineering_approved')
    evidence=publish(s.base,'source_record',data)
    a=s.validate(a.aggregate_id,a.version,actor='validator',expected_etag=a.etag)
    return s.approve(a.aggregate_id,a.version,reviewer='reviewer',evidence=evidence.ref,qualification_statement='仅软件测试批准依据，不是工程验证',expected_etag=a.etag)

def test_create_draft_internal_edges_restart_original_unchanged(setup):
    s,c,p=setup; raw=p.read_bytes(); a=create(s,c,p)
    assert a.state=='draft' and len(a.members)==4
    assert s.repository.db.execute('SELECT COUNT(*) FROM records').fetchone()[0]==0
    assert s.repository.db.execute('SELECT COUNT(*) FROM region_edges').fetchone()[0]==6
    assert p.read_bytes()==raw and s._asset(a).read_bytes()==raw
    with pytest.raises(M1Error): s.base.get_version(a.members[2].ref)
    r=RegionRepository(s.repository.path,readonly=True)
    try: assert RegionAggregateService(r,asset_root=s.asset_root,owner_project_id=s.owner).get(a.aggregate_id,1)==a
    finally: r.close()

@pytest.mark.parametrize('step',[1,2,3,4])
def test_database_failure_rolls_every_member_and_asset_back(setup,step):
    s,c,p=setup
    # Trigger deterministic SQLite failure after N preceding members have written.
    s.repository.db.set_authorizer(None)
    s.repository.db.create_function('inject_failure',0,lambda: (_ for _ in ()).throw(RuntimeError('injected')))
    s.repository.db.execute(f'''CREATE TRIGGER test_fail BEFORE INSERT ON region_members WHEN (SELECT count(*) FROM region_members)={step-1} BEGIN SELECT inject_failure(); END''')
    with pytest.raises(M1Error): create(s,c,p)
    for table in ('region_aggregates','region_members','region_edges','assets','records'):
        assert s.repository.db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]==0
    assert not list(s.asset_root.rglob('*.*'))

@pytest.mark.parametrize('phase',['copy','rename','verify'])
def test_asset_failure_zero_database_commit(setup,monkeypatch,phase):
    s,c,p=setup
    if phase=='copy':
        original=Path.open
        def failing(path,*args,**kw):
            if path.suffix=='.part': raise PermissionError('asset copy failed')
            return original(path,*args,**kw)
        monkeypatch.setattr(Path,'open',failing)
    elif phase=='rename':
        monkeypatch.setattr('modules.module1_basic_data.region_service.os.rename',lambda *a: (_ for _ in ()).throw(PermissionError('rename failed')))
    else: monkeypatch.setattr(s,'_asset',lambda *a: (_ for _ in ()).throw(M1Error('bad','map','verify failed')))
    with pytest.raises((OSError,M1Error)): create(s,c,p)
    assert s.repository.db.execute('SELECT COUNT(*) FROM region_aggregates').fetchone()[0]==0
    assert s.repository.db.execute('SELECT COUNT(*) FROM assets').fetchone()[0]==0
    assert not list(s.asset_root.rglob('*.*'))

def test_members_cross_aggregate_and_direct_writes_rejected(setup):
    s,c,p=setup; a=create(s,c,p); b=create(s,c,p)
    other=RegionAggregateService(s.repository,asset_root=s.asset_root,owner_project_id='workspace-b')
    with pytest.raises(M1Error): other.get(a.aggregate_id,1)
    with pytest.raises(ValueError): a.model_copy(update={'members':(*a.members[:3],b.members[3])})
    w=a.members[3]
    with pytest.raises(ValueError): a.model_copy(update={'members':(*a.members[:3],w.model_copy(update={'selected_record_versions':(b.members[0].ref,)}))})
    with pytest.raises(M1Error): s.base.create_draft('well_record',w.payload(),actor='a',change_reason='bad',dependencies=w.selected_record_versions)
    with pytest.raises(sqlite3.DatabaseError): s.repository.db.execute("UPDATE region_aggregates SET state='published'")
    with pytest.raises(M1Error): s.save_station(a.aggregate_id,1,StationInput(well_name='x',x_m=1.,y_m=1.),actor='a',expected_etag=a.etag,well_id=b.control_well_id)

def test_wells_update_delete_cas_and_control_only_once(setup):
    s,c,p=setup; a=create(s,c,p); before=a
    a=s.save_station(a.aggregate_id,1,StationInput(well_name='二号井站',x_m=10.,y_m=20.),actor='author',expected_etag=a.etag)
    w=a.members[-1]
    with pytest.raises(M1Error): s.delete_station(a.aggregate_id,1,w.ref.record_id,expected_etag=before.etag,actor='a')
    a=s.save_station(a.aggregate_id,1,StationInput(well_name='二号井站',x_m=20.,y_m=30.),actor='a',expected_etag=a.etag,well_id=w.ref.record_id)
    assert a.members[-1].payload()['x_m']==20
    a=s.delete_station(a.aggregate_id,1,w.ref.record_id,expected_etag=a.etag,actor='a')
    assert len(a.members)==4
    with pytest.raises(M1Error): s.delete_station(a.aggregate_id,1,a.control_well_id,expected_etag=a.etag,actor='a')

def test_no_auto_review_or_publication_and_unqualified_evidence(setup):
    s,c,p=setup; a=create(s,c,p)
    with pytest.raises(M1Error): s.publish(a.aggregate_id,1,publisher='p',expected_etag=a.etag)
    a=s.validate(a.aggregate_id,1,actor='v',expected_etag=a.etag)
    assert a.state=='validated' and all(r.quality_status=='not_judged' for r in a.members)
    with pytest.raises(M1Error): s.approve(a.aggregate_id,1,reviewer='author',evidence=a.members[0].ref,qualification_statement='x',expected_etag=a.etag)
    with pytest.raises(M1Error): s.approve(a.aggregate_id,1,reviewer='other',evidence=a.members[0].ref,qualification_statement='x',expected_etag=a.etag)

@pytest.mark.parametrize('synthetic',[False,True])
def test_publish_reuses_frozen_quality_and_immutable_lifecycle(setup,synthetic):
    s,c,p=setup; a=reviewed(s,create(s,c,p),synthetic=synthetic)
    a=s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)
    assert a.state=='published'
    assert {s.base.get_version(r.ref).quality_status for r in a.members}==({'screening_only'} if synthetic else {'formal'})
    original=canonical(a)
    with pytest.raises(M1Error): s.update(a.aggregate_id,1,c,p,actor='a',expected_etag=a.etag)
    next_a=s.revise(a.aggregate_id,1,actor='newauthor')
    assert next_a.version==2 and next_a.state=='draft'
    assert canonical(s.get(a.aggregate_id,1))==original

def test_publish_one_failure_all_objects_rollback(setup,monkeypatch):
    s,c,p=setup; a=reviewed(s,create(s,c,p))
    original=Module1Service.publish_version
    def fail(service,ref,**kw):
        if ref.kind=='well_record': raise M1Error('injected','well','publish failure')
        return original(service,ref,**kw)
    monkeypatch.setattr(Module1Service,'publish_version',fail)
    with pytest.raises(M1Error): s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)
    assert s.get(a.aggregate_id,1)==a
    assert s.repository.db.execute('SELECT count(*) FROM records').fetchone()[0]==1 # preexisting evidence only

def test_migration_existing_content_repeat_and_failure_recovery(tmp_path,monkeypatch):
    from module1_support import graph
    s,r,b=graph(tmp_path/'old.sqlite',engineering=True)
    rows=s.repository.db.execute('SELECT document FROM records ORDER BY kind,id').fetchall(); s.repository.close()
    backup=migrate_region_extension(tmp_path/'old.sqlite'); assert backup.exists()
    assert migrate_region_extension(tmp_path/'old.sqlite') is None
    s=Module1Service(SQLiteRepository(tmp_path/'old.sqlite'))
    assert s.repository.db.execute('SELECT document FROM records ORDER BY kind,id').fetchall()==rows
    assert s.verify_bundle(b)==b; s.repository.close()
    import modules.module1_basic_data.region_repository as rr
    monkeypatch.setattr(rr,'DDL',(*rr.DDL[:3],'invalid SQL'))
    with pytest.raises(sqlite3.Error): migrate_region_extension(tmp_path/'bad.sqlite')
    with sqlite3.connect(tmp_path/'bad.sqlite') as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='region_extension'").fetchone()

@pytest.mark.parametrize('field,value',[('east_west_m',0),('north_south_m',-1),('east_west_m','100'),('north_up',False),('north_up',1),('east_west_m',float('inf'))])
def test_invalid_calibration_fail_closed(setup,field,value):
    s,c,p=setup
    with pytest.raises(ValueError): s.create({**c.model_dump(),field:value},p,actor='a')
    assert s.list_regions()==()

@pytest.mark.parametrize('kind',['missing','corrupt','unsupported'])
def test_bad_image_no_business_records(setup,kind):
    s,c,p=setup
    if kind=='missing': p=p.with_name('absent.png')
    elif kind=='corrupt': p.write_bytes(b'not an image')
    else: p=p.with_suffix('.gif'); Image.new('RGB',(10,10)).save(p)
    with pytest.raises(M1Error): create(s,c,p)
    assert s.list_regions()==()

def test_asset_loss_after_restart_rejected_not_auto_recognized(setup):
    s,c,p=setup; a=create(s,c,p); s._asset(a).unlink()
    with pytest.raises(M1Error): s.get(a.aggregate_id,1)
    assert s.repository.aggregate(s.owner,a.aggregate_id,1).state=='draft' # retained, not silently recreated

def test_development_origin_never_upgraded_by_engineering_evidence(setup):
    s,c,p=setup; c=c.model_copy(update={'quality_origin':'development_synthetic'})
    a=reviewed(s,create(s,c,p)); a=s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)
    assert all(s.base.get_version(r.ref).quality_status=='screening_only' for r in a.members)

def test_evidence_withdrawal_blocks_whole_publication(setup):
    s,c,p=setup; a=reviewed(s,create(s,c,p))
    s.base.withdraw_version(a.evidence_ref,actor='owner',reason='withdraw qualification')
    with pytest.raises(M1Error): s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)
    assert s.get(a.aggregate_id,1)==a
    assert s.repository.db.execute('SELECT count(*) FROM records').fetchone()[0]==1

def test_release_revision_and_withdraw_are_atomic_preserve_history(setup):
    s,c,p=setup; a=reviewed(s,create(s,c,p)); a=s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)
    hashes={r.ref:s.base.get_version(r.ref).content_sha256 for r in a.members}
    b=s.revise(a.aggregate_id,1,actor='newauthor')
    b=s.save_station(b.aggregate_id,b.version,StationInput(well_name='定位基准井站',x_m=600.,y_m=200.,longitude_deg=105.,latitude_deg=30.),well_id=b.control_well_id,actor='newauthor',expected_etag=b.etag)
    b=reviewed(s,b); b=s.publish(b.aggregate_id,b.version,publisher='publisher',expected_etag=b.etag)
    assert s.get(a.aggregate_id,1).state=='superseded'
    assert all(s.base.get_version(ref).content_sha256==h for ref,h in hashes.items())
    with pytest.raises(M1Error): s.base.update_draft(b.members[3].ref,{},actor='x',change_reason='bad',expected_etag=1)
    s.withdraw(b.aggregate_id,b.version,actor='owner',reason='data withdrawn')
    assert all(s.base.get_version(r.ref).lifecycle_status=='withdrawn' for r in b.members)

def test_published_station_cannot_be_deleted_even_in_new_draft(setup):
    s,c,p=setup; a=create(s,c,p)
    a=s.save_station(a.aggregate_id,1,StationInput(well_name='保留井站',x_m=10.,y_m=20.),actor='author',expected_etag=a.etag)
    a=reviewed(s,a); a=s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)
    b=s.revise(a.aggregate_id,1,actor='newauthor')
    with pytest.raises(M1Error): s.delete_station(b.aggregate_id,2,b.members[-1].ref.record_id,actor='newauthor',expected_etag=b.etag)

def test_raw_sql_cannot_inject_or_delete_members(setup):
    s,c,p=setup; a=create(s,c,p)
    with sqlite3.connect(s.repository.path) as db:
        for sql in ("DELETE FROM region_members", "UPDATE region_aggregates SET state='published'", "DELETE FROM region_edges"):
            with pytest.raises(sqlite3.DatabaseError): db.execute(sql)
    assert s.get(a.aggregate_id,1)==a

def test_pending_revision_cannot_publish_old_approval(setup):
    s,c,p=setup; a=reviewed(s,create(s,c,p)); s.revise(a.aggregate_id,1,actor='other')
    with pytest.raises(M1Error): s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)

def test_cleanup_failure_keeps_explicit_recovery_receipt_not_business_data(setup,monkeypatch):
    s,c,p=setup
    monkeypatch.setattr(s,'_asset',lambda *a: (_ for _ in ()).throw(M1Error('injected','map','rollback')))
    original=Path.unlink
    def fail(path,*args,**kw):
        if path.parent.name=='region_maps' and path.suffix=='.png': raise PermissionError('cleanup blocked')
        return original(path,*args,**kw)
    monkeypatch.setattr(Path,'unlink',fail)
    with pytest.raises(M1Error) as caught: create(s,c,p)
    assert caught.value.code=='asset_recovery_required'
    assert len(list(s.asset_root.rglob('*.pending')))==1
    assert s.list_regions()==()
    assert s.repository.db.execute('SELECT count(*) FROM assets').fetchone()[0]==0
