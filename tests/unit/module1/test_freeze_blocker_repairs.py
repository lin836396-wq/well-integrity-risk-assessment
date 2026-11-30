"""V51 B01--B05 regressions; expected rejection/values are independent.

Legacy databases are copied into pytest temporary space, never migrated in
place in historical evidence. Declared engineering fixtures test software only.
"""
import json
import hashlib
import sqlite3
from pathlib import Path
import pytest
from module1_support import graph,source_data
from modules.module1_basic_data import Module1Service,SQLiteRepository,apply_published_context
from modules.module1_basic_data.contracts import PublicationBundle,RecordRef,canonical
from modules.module1_basic_data.repositories import M1Error
from modules.module1_basic_data.importers import write_template,read_preview,commit_preview,write_bundle,read_bundle
from modules.module2_scenario import Module2Scenario,Module2ApplicationService
from data import standard_scenario

ROOT=Path(__file__).resolve().parents[4]
V51=ROOT/'04_计算与测试结果/51_模块1第一阶段限定范围最终冻结审查_V0.1'
def fingerprint(v):return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def forge(b,field):
    d=b.model_dump(mode='json');d['bundle_id']='review-new-id';d['payload']['bundle_id']=d['bundle_id']
    if field=='coordinate':d['payload']['well_default']['x_m']=100.
    if field=='version':d['payload']['well_default']['version']='999'
    if field=='quality':
        d['payload']['quality_status']='formal';d['validation_summary']['quality_status']='formal'
        for s in d['payload']['source_records']:s.update(source_type='report',quality_origin='engineering_approved')
    if field=='crs':d['payload']['coordinate_system']['origin_description']='false origin';d['payload']['coordinate_system']['definition_sha256']=fingerprint({k:v for k,v in d['payload']['coordinate_system'].items() if k!='definition_sha256'})
    if field=='orphan':
        ref={'kind':'source_record','record_id':'missing','version':99}
        d['selected_record_versions'].append(ref);d['payload']['selected_record_versions'].append(ref);d['record_hashes'].append({'ref':ref,'content_sha256':'0'*64})
    d['payload']['content_sha256']=fingerprint({k:v for k,v in d['payload'].items() if k!='content_sha256'})
    d['payload_sha256']=fingerprint(d['payload']);d['validation_summary']['content_sha256']=d['payload']['content_sha256']
    return PublicationBundle.from_dict(d)

@pytest.mark.parametrize('key',['project','well','mixture','source'])
def test_no_published_downgrade_repository(tmp_path,key):
    s,r,b=graph(tmp_path/'db');old=r[key]
    try:
        bad=old.model_copy(update={'lifecycle_status':'draft','etag':old.etag+1})
        with pytest.raises(M1Error,match='transition'):
            with s.repository.transaction():s.repository.put(bad,old.etag)
        assert s.get_version(old.ref)==old and s.verify_bundle(b)==b
    finally:s.repository.close()

@pytest.mark.parametrize('change',[{'selected_record_versions':()}, {'quality_status':'formal'}, {'approved_by':'forged'},{'lifecycle_status':'withdrawn','withdrawal_reason':'fake'}])
def test_published_metadata_no_direct_write(tmp_path,change):
    s,r,_=graph(tmp_path/'db');old=r['well']
    try:
        with pytest.raises(M1Error):
            with s.repository.transaction():s.repository.put(old.model_copy(update={**change,'etag':old.etag+1}),old.etag)
        assert s.get_version(old.ref)==old
    finally:s.repository.close()

@pytest.mark.parametrize('status',['validated','published'])
def test_repository_cannot_forge_review_or_publication(tmp_path,status):
    s=Module1Service(SQLiteRepository(tmp_path/'db'))
    try:
        d=s.create_draft('source_record',source_data(),actor='author',change_reason='test')
        forged=d.model_copy(update=dict(lifecycle_status=status,quality_status='formal',approved_by='r',approved_at='2026-09-27T01:00:00+08:00',published_by='p',published_at='2026-09-27T02:00:00+08:00',etag=2))
        with pytest.raises(M1Error):
            with s.repository.transaction():s.repository.put(forged,d.etag)
        assert s.get_version(d.ref).lifecycle_status=='draft'
    finally:s.repository.close()

@pytest.mark.parametrize('external',[False,True])
@pytest.mark.parametrize('sql',["UPDATE records SET status='draft'",'DELETE FROM records',"UPDATE bundles SET sha256='fake'",'DELETE FROM downstream_refs',"INSERT INTO downstream_refs VALUES ('fake','well_record','missing',1)"])
def test_raw_sql_writes_fail_closed(tmp_path,external,sql):
    s,r,b=graph(tmp_path/'db');db=sqlite3.connect(tmp_path/'db') if external else s.repository.db
    try:
        with pytest.raises(sqlite3.Error):db.execute(sql)
        if external:db.rollback()
        assert s.get_version(r['well'].ref)==r['well']
    finally:
        if external:db.close()
        s.repository.close()

@pytest.mark.parametrize('field',['coordinate','version','quality','crs','orphan'])
def test_rehashed_new_bundle_rejected_at_registration_and_consume(tmp_path,field):
    s,r,b=graph(tmp_path/'db')
    try:
        bad=forge(b,field);before=s.repository.db.execute('SELECT count(*) FROM bundles').fetchone()[0]
        with pytest.raises(M1Error):
            with s.repository.transaction():s.repository.put_bundle(bad)
        assert s.repository.db.execute('SELECT count(*) FROM bundles').fetchone()[0]==before
        assert not s.repository.db.execute('PRAGMA foreign_key_check').fetchall()
        with pytest.raises(M1Error):s.verify_bundle(bad)
        with pytest.raises(M1Error):apply_published_context(s,bad,Module2Scenario(**standard_scenario(),scenario_name='test'))
    finally:s.repository.close()

def test_screening_archive_is_not_formal_consumer(tmp_path):
    s,r,b=graph(tmp_path/'db')
    try:
        assert s.verify_bundle(b).payload.quality_status=='screening_only'
        assert write_bundle(s,b,tmp_path,'archive.json')==read_bundle(s,tmp_path,'archive.json')
        for value in (b,b.model_dump(),b.to_json()):
            with pytest.raises(M1Error,match='screening'):s.export_m2_context(value)
            with pytest.raises(M1Error,match='screening'):apply_published_context(s,value,Module2Scenario(**standard_scenario(),scenario_name='test'))
    finally:s.repository.close()

def test_qualified_chain_still_861_and_no_db_mutation(tmp_path):
    s,r,b=graph(tmp_path/'db',engineering=True)
    try:
        n=apply_published_context(s,b,Module2Scenario(**standard_scenario(),scenario_name='explicit'))
        snap,report=Module2ApplicationService().create_snapshot(n)
        assert report.can_snapshot and snap.grid_shape==(41,21)
        assert snap.source_x_m==0 and snap.source_y_m==0
        assert [(x.component_id,x.mole_fraction) for x in snap.components]==[('CH4',.9),('H2S',.1)]
        assert s.get_version(r['well'].ref)==r['well']
    finally:s.repository.close()

def test_validation_is_not_formal_until_review_and_publish(tmp_path):
    s=Module1Service(SQLiteRepository(tmp_path/'db'))
    try:
        data={**source_data(),'source_type':'report','quality_origin':'engineering_approved'}
        d=s.create_draft('source_record',data,actor='a',change_reason='software fixture')
        assert s.validate_version(d.ref,actor='v').quality_status=='not_judged'
        assert s.get_version(d.ref).quality_status=='not_judged'
        with pytest.raises(M1Error):s.publish_version(d.ref,publisher='p')
        s.approve_version(d.ref,reviewer='r')
        assert s.get_version(d.ref).quality_status!='formal'
        assert s.publish_version(d.ref,publisher='p').quality_status=='formal'
    finally:s.repository.close()

def test_import_cannot_inject_quality_or_publish(tmp_path):
    s=Module1Service(SQLiteRepository(tmp_path/'db'))
    try:
        with pytest.raises(M1Error):write_template(tmp_path,'bad.json',[{'kind':'source_record','payload_json':canonical({**source_data(),'quality_status':'formal'})}])
        pre=write_template(tmp_path,'good.json',[{'kind':'source_record','payload_json':canonical(source_data())}])
        r=commit_preview(s,tmp_path,pre,confirmed_sha256=pre.sha256,actor='a',change_reason='import')[0]
        assert r.lifecycle_status=='draft' and r.quality_status=='not_judged'
        with pytest.raises(M1Error):s.publish_version(r.ref,publisher='p')
    finally:s.repository.close()

def test_missing_dependency_and_true_fk(tmp_path):
    s=Module1Service(SQLiteRepository(tmp_path/'db'))
    try:
        with pytest.raises(M1Error):s.create_draft('source_record',source_data(),actor='a',change_reason='orphan',dependencies=[RecordRef(kind='source_record',record_id='missing',version=1)])
        assert s.repository.db.execute('SELECT count(*) FROM records').fetchone()[0]==0
        tables={r[2] for r in s.repository.db.execute('PRAGMA foreign_key_list(downstream_refs)')}
        assert tables=={'records','bundles'}
        assert {r[2] for r in s.repository.db.execute('PRAGMA foreign_key_list(record_dependencies)')}=={'records'}
    finally:s.repository.close()

def legacy_copy(tmp_path,case='A26'):
    src=V51/'attacks'/case/'review.sqlite';p=tmp_path/'legacy.sqlite';p.write_bytes(src.read_bytes());return p

def test_legacy_valid_readonly_then_explicit_migration(tmp_path):
    p=legacy_copy(tmp_path);before=p.read_bytes()
    s=Module1Service(SQLiteRepository(p,readonly=True))
    b=json.loads((V51/'attacks/A26/initial_bundle.json').read_text(encoding='utf-8'))
    try:assert s.verify_bundle(b).payload.quality_status=='formal'
    finally:s.repository.close()
    assert p.read_bytes()==before
    with pytest.raises(M1Error,match='explicitly migrate'):SQLiteRepository(p)
    SQLiteRepository.migrate_v1(p)
    s=Module1Service(SQLiteRepository(p))
    try:
        assert s.repository.db.execute('PRAGMA user_version').fetchone()[0]==2
        assert s.verify_bundle(b).payload.quality_status=='formal'
        assert not s.repository.db.execute('PRAGMA foreign_key_check').fetchall()
    finally:s.repository.close()

@pytest.mark.parametrize('case',['A06','A08','A37','A39','A40','A41'])
def test_invalid_legacy_migration_rejected_without_rewrite(tmp_path,case):
    p=legacy_copy(tmp_path,case);before=p.read_bytes()
    with pytest.raises(M1Error):SQLiteRepository.migrate_v1(p)
    assert p.read_bytes()==before

@pytest.mark.parametrize('case',['A06','A08','A37'])
def test_existing_legacy_forged_bundle_rejected_on_consumption(tmp_path,case):
    p=legacy_copy(tmp_path,case);s=Module1Service(SQLiteRepository(p,readonly=True))
    try:
        bad=json.loads((V51/'attacks'/case/'forged_bundle.json').read_text(encoding='utf-8'))
        with pytest.raises(M1Error):s.export_m2_context(bad)
    finally:s.repository.close()

@pytest.mark.parametrize('sql',['DROP TRIGGER guard_records_update','PRAGMA foreign_keys=OFF','PRAGMA writable_schema=ON','PRAGMA user_version=1'])
def test_application_sql_cannot_disable_guards(tmp_path,sql):
    r=SQLiteRepository(tmp_path/'db')
    try:
        with pytest.raises(sqlite3.DatabaseError,match='authorized'):r.db.execute(sql)
        assert r.db.execute('PRAGMA foreign_keys').fetchone()[0]==1
        assert r.db.execute('PRAGMA user_version').fetchone()[0]==2
    finally:r.close()

def test_migration_fault_rolls_back_schema_and_data(tmp_path,monkeypatch):
    import modules.module1_basic_data.repositories as repos
    p=legacy_copy(tmp_path);before=p.read_bytes()
    original=repos._guards
    def broken():
        yield next(original())
        raise sqlite3.OperationalError('injected migration fault')
    monkeypatch.setattr(repos,'_guards',broken)
    with pytest.raises(M1Error,match='migration fault'):SQLiteRepository.migrate_v1(p)
    assert p.read_bytes()==before
