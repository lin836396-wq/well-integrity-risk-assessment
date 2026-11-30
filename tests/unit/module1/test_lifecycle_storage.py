import sqlite3
import pytest
from module1_support import graph,publish,source_data
from modules.module1_basic_data import Module1Service,SQLiteRepository
from modules.module1_basic_data.repositories import M1Error
from modules.module1_basic_data.contracts import RecordRef,canonical,digest

def test_incomplete_draft_aggregates_errors_without_defaults(tmp_path):
    svc=Module1Service(SQLiteRepository(tmp_path/'d.db'))
    try:
        r=svc.create_draft('project_record',{},actor='a',change_reason='incomplete')
        report=svc.validate_version(r.ref,actor='v')
        assert len(report.errors)>=3 and report.quality_status=='invalid'
        assert svc.get_version(r.ref).lifecycle_status=='draft'
        assert 'primary_coordinate_system_id' not in r.payload()
        with pytest.raises(M1Error):svc.publish_version(r.ref,publisher='p')
    finally:svc.repository.close()

def test_full_graph_binding_missing_is_not_zero_and_persistence(tmp_path):
    path=tmp_path/'中文.db';svc,r,b=graph(path)
    assert b.payload.quality_status=='screening_only'
    assert b.payload.well_default.ground_elevation_m is None
    assert b.payload.ground_elevation_status=='unknown'
    assert b.payload.surface_category_status=='unknown'
    assert b.payload.h2s_mole_fraction==.1
    assert b.payload.coordinate_unit=='m' and b.payload.molar_mass_unit=='kg/mol'
    assert b.payload.project_version==1
    assert {x.kind for x in b.selected_record_versions}=={'project_record','coordinate_system','well_record','source_record','gas_mixture'}
    svc.repository.close()
    svc=Module1Service(SQLiteRepository(path))
    try:
        assert svc.verify_bundle(b)==b
        assert svc.get_current_version('well_record',r['well'].ref.record_id)==r['well']
        assert b.bundle_id in svc.list_downstream_references(r['source'].ref)
        assert len(svc.repository.audit_rows())==21
    finally:svc.repository.close()

def test_version_supersession_withdrawal_and_historical_only(tmp_path):
    svc,r,b=graph(tmp_path/'d.db')
    try:
        before=r['well'].payload_json
        with pytest.raises(M1Error,match='only drafts'):svc.update_draft(r['well'].ref,{'x_m':1},expected_etag=r['well'].etag,actor='a',change_reason='bad')
        new=svc.create_next_version(r['well'].ref,actor='next-author',change_reason='new measured x')
        assert new.ref.record_id==r['well'].ref.record_id and new.ref.version==2
        svc.update_draft(new.ref,{'x_m':123.},expected_etag=1,actor='next-author',change_reason='new x')
        assert not svc.validate_version(new.ref,actor='v').errors
        svc.approve_version(new.ref,reviewer='r');svc.publish_version(new.ref,publisher='p')
        old=svc.get_version(r['well'].ref)
        assert old.lifecycle_status=='superseded' and old.payload_json==before
        assert svc.diff_versions(old.ref,new.ref)['x_m']==(0.,123.)
        with pytest.raises(M1Error):svc.verify_bundle(b)
        assert svc.verify_bundle(b,historical_replay=True)==b
        withdrawn=svc.withdraw_version(new.ref,actor='p',reason='source correction')
        assert withdrawn.withdrawal_reason=='source correction' and withdrawn.withdrawn_at
        with pytest.raises(M1Error):svc.get_current_version('well_record',new.ref.record_id)
        assert svc.repository.references(old.ref)==(b.bundle_id,)
    finally:svc.repository.close()

def test_roles_repeat_publish_and_cas_between_connections(tmp_path):
    p=tmp_path/'d.db';svc=Module1Service(SQLiteRepository(p));other=Module1Service(SQLiteRepository(p))
    try:
        r=svc.create_draft('source_record',source_data(),actor='a',change_reason='first')
        svc.update_draft(r.ref,{'title':'changed'},expected_etag=1,actor='a',change_reason='edit')
        with pytest.raises(M1Error,match='stale'):other.update_draft(r.ref,{'title':'lost'},expected_etag=1,actor='b',change_reason='concurrent')
        assert not svc.validate_version(r.ref,actor='v').errors
        with pytest.raises(M1Error):svc.approve_version(r.ref,reviewer='a')
        svc.approve_version(r.ref,reviewer='r')
        with pytest.raises(M1Error):svc.publish_version(r.ref,publisher='r')
        svc.publish_version(r.ref,publisher='p')
        with pytest.raises(M1Error):other.publish_version(r.ref,publisher='p')
    finally:svc.repository.close();other.repository.close()

def test_atomic_record_and_audit_rollback(tmp_path,monkeypatch):
    svc=Module1Service(SQLiteRepository(tmp_path/'d.db'))
    try:
        def fail(**kwargs):raise sqlite3.OperationalError('injected audit write failure')
        monkeypatch.setattr(svc.repository,'audit',fail)
        with pytest.raises(M1Error,match='injected'):svc.create_draft('source_record',source_data(),actor='a',change_reason='r')
        assert svc.repository.db.execute('select count(*) from records').fetchone()[0]==0
    finally:svc.repository.close()

def test_atomic_supersession_rollback(tmp_path,monkeypatch):
    svc,r,b=graph(tmp_path/'d.db')
    try:
        new=svc.create_next_version(r['well'].ref,actor='a',change_reason='next')
        svc.validate_version(new.ref,actor='v');svc.approve_version(new.ref,reviewer='r')
        original=svc.repository.audit
        def fail(**kw):
            if kw['action']=='publish':raise sqlite3.OperationalError('publish audit fault')
            return original(**kw)
        monkeypatch.setattr(svc.repository,'audit',fail)
        with pytest.raises(M1Error):svc.publish_version(new.ref,publisher='p')
        assert svc.get_version(r['well'].ref).lifecycle_status=='published'
        assert svc.get_version(new.ref).lifecycle_status=='validated'
        assert svc.verify_bundle(b)==b
    finally:svc.repository.close()

def test_missing_source_coordinate_and_datum_gates(tmp_path):
    svc,r,_=graph(tmp_path/'d.db')
    try:
        for changes,code in (({'coordinate_system_version':'999'},'coordinate_mismatch'),({'ground_elevation_m':100},'coordinate_mismatch'),({'source_record_ids':['missing']},'source_unapproved')):
            data=r['well'].payload();data.pop('well_id');data.pop('version');data.update(changes)
            d=svc.create_draft('well_record',data,actor='a',change_reason='invalid',dependencies=r['well'].selected_record_versions)
            assert code in {e.code for e in svc.validate_record(d.ref).errors}
        data=r['mixture'].payload();data.pop('gas_mixture_id');data.pop('version');data['composition_sha256']=None
        d=svc.create_draft('gas_mixture',data,actor='a',change_reason='no evidence')
        assert 'source_unapproved' in {e.code for e in svc.validate_record(d.ref).errors}
    finally:svc.repository.close()

def test_unapproved_source_cannot_publish(tmp_path):
    svc=Module1Service(SQLiteRepository(tmp_path/'d.db'))
    try:
        d=svc.create_draft('source_record',{**source_data(),'approval_status':'draft'},actor='a',change_reason='not approved')
        assert 'source_unapproved' in {e.code for e in svc.validate_version(d.ref,actor='v').errors}
        with pytest.raises(M1Error):svc.publish_version(d.ref,publisher='p')
    finally:svc.repository.close()

def test_db_readonly_corrupt_and_unsupported_version(tmp_path):
    p=tmp_path/'d.db';repo=SQLiteRepository(p);repo.close()
    repo=SQLiteRepository(p,readonly=True)
    try:
        with pytest.raises(M1Error):Module1Service(repo).create_draft('source_record',source_data(),actor='a',change_reason='r')
    finally:repo.close()
    bad=tmp_path/'corrupt.db';bad.write_bytes(b'not SQLite')
    with pytest.raises(M1Error):SQLiteRepository(bad)
    db=sqlite3.connect(p);db.execute('pragma user_version=999');db.close()
    with pytest.raises(M1Error,match='Unsupported'):SQLiteRepository(p)

def test_record_and_bundle_corruption_detected(tmp_path):
    svc,r,b=graph(tmp_path/'d.db')
    try:
        raw=r['well'].model_dump();raw['payload_json']=canonical({**r['well'].payload(),'x_m':900})
        with pytest.raises(sqlite3.IntegrityError,match='controlled write'):
            svc.repository.db.execute('update records set document=? where kind=? and id=?',(canonical(raw),'well_record',r['well'].ref.record_id))
        assert svc.get_version(r['well'].ref)==r['well']
        with pytest.raises(sqlite3.IntegrityError,match='controlled write'):
            svc.repository.db.execute('update bundles set sha256=?',('0'*64,))
        assert svc.verify_bundle(b)==b
    finally:svc.repository.close()

def test_sources_with_asset_rechecked_on_consume(tmp_path):
    asset=tmp_path/'原始来源.txt';asset.write_text('evidence',encoding='utf-8')
    svc=Module1Service(SQLiteRepository(tmp_path/'d.db'),asset_root=tmp_path)
    try:
        aid,h=svc.register_source_asset(asset.name)
        r=publish(svc,'source_record',{**source_data(),'file_asset_id':aid,'sha256':h})
        assert not svc.validate_record(r.ref).errors
        asset.write_text('changed',encoding='utf-8')
        assert 'artifact_integrity_error' in {e.code for e in svc.validate_record(r.ref).errors}
    finally:svc.repository.close()

def test_wrong_schema_bare_payload_and_draft_bundle_rejected(tmp_path):
    svc,r,b=graph(tmp_path/'d.db')
    try:
        for value in (b.payload.model_dump(),{**b.model_dump(),'schema_version':'m1_to_m2_context_v9'}, {**b.model_dump(),'payload_sha256':'0'*64}):
            with pytest.raises(M1Error):svc.verify_bundle(value)
        new=svc.create_next_version(r['well'].ref,actor='a',change_reason='draft')
        with pytest.raises(M1Error):svc.build_publication_bundle(project=r['project'].ref,well=new.ref,mixture=r['mixture'].ref,base_source=r['source'].ref,publisher='p')
        with pytest.raises(M1Error):svc.verify_bundle(b,historical_replay='false')
    finally:svc.repository.close()

def test_withdrawn_transitive_evidence_blocks_publish_and_new_bundle(tmp_path):
    svc,r,b=graph(tmp_path/'d.db')
    try:
        extra=publish(svc,'source_record',source_data())
        new=svc.create_next_version(r['well'].ref,actor='a',change_reason='next')
        # A new direct source cannot mask the old source used by the CRS/project.
        svc.update_draft(new.ref,{'source_record_ids':[extra.ref.record_id]},expected_etag=1,actor='a',change_reason='different direct source',
                         dependencies=[extra.ref,r['coordinate'].ref,r['project'].ref])
        svc.withdraw_version(r['source'].ref,actor='p',reason='evidence withdrawn')
        report=svc.validate_record(new.ref)
        assert any(e.code=='source_unapproved' and 'transitive' in e.message for e in report.errors)
        with pytest.raises(M1Error):svc.verify_bundle(b)
        assert svc.verify_bundle(b,historical_replay=True)==b
    finally:svc.repository.close()

def test_duplicate_dependency_mixed_version_and_fake_status(tmp_path):
    svc,r,b=graph(tmp_path/'d.db')
    try:
        with pytest.raises(M1Error):svc.create_draft('source_record',source_data(),actor='a',change_reason='dup',dependencies=[r['source'].ref,r['source'].ref])
        raw=r['source'].model_dump();raw['lifecycle_status']='draft'
        with pytest.raises(sqlite3.IntegrityError,match='controlled write'):
            svc.repository.db.execute('update records set document=? where id=?',(canonical(raw),r['source'].ref.record_id))
        assert svc.get_version(r['source'].ref)==r['source']
    finally:svc.repository.close()
