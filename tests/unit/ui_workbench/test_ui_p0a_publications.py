"""P0-A M1 boundary: approvals here are software fixtures, not engineering data."""
import json
from pathlib import Path
import pytest
from module1_support import graph
from leak_risk_desktop.workspace import Workspace,digest
from leak_risk_desktop.publications import verify_publication


@pytest.fixture
def formal(tmp_path):
    db=tmp_path/'m1.sqlite';svc,records,bundle=graph(db,engineering=True)
    yield Workspace(workspace_id='ui',name='软件测试',m1_database=str(db)),svc,records,bundle,tmp_path
    svc.repository.close()


def test_known_id_and_complete_json_both_use_m1_gate_readonly(formal):
    w,svc,records,b,tmp=formal
    p=tmp/'bundle.json';p.write_text(b.model_dump_json(),encoding='utf-8')
    before=digest(Path(w.m1_database).read_bytes())
    by_id=verify_publication(w,bundle_id=b.bundle_id);by_file=verify_publication(w,bundle_file=str(p))
    assert by_id.formal_eligible and by_file.formal_eligible
    assert by_id.reference.payload_sha256==b.payload_sha256
    assert digest(Path(w.m1_database).read_bytes())==before
    assert verify_publication(w,reference=by_file.reference)==by_file


def test_screening_is_history_only(tmp_path):
    db=tmp_path/'synthetic.sqlite';svc,r,b=graph(db)
    try:
        w=Workspace(workspace_id='ui',name='开发筛查',m1_database=str(db))
        with pytest.raises(ValueError):verify_publication(w,bundle_id=b.bundle_id)
        view=verify_publication(w,bundle_id=b.bundle_id,historical=True)
        assert view.quality=='screening_only' and not view.formal_eligible
    finally:svc.repository.close()


def test_even_formal_history_view_cannot_grant_normal_eligibility(formal):
    w,_,_,b,_=formal
    assert not verify_publication(w,bundle_id=b.bundle_id,historical=True).formal_eligible


def test_withdrawn_reference_rechecked_not_cached(formal):
    w,svc,r,b,_=formal;ref=verify_publication(w,bundle_id=b.bundle_id).reference
    svc.withdraw_version(r['well'].ref,actor='reviewer',reason='test withdrawal')
    with pytest.raises(ValueError):verify_publication(w,reference=ref)
    assert not verify_publication(w,reference=ref,historical=True).formal_eligible


@pytest.mark.parametrize('kind',['bare','edited','rehashed','unregistered'])
def test_forged_envelopes_and_payload_rejected(formal,kind):
    w,_,_,b,tmp=formal;d=b.model_dump(mode='json')
    if kind=='bare':d=d['payload']
    elif kind=='unregistered':d['bundle_id']='invented'
    else:
        d['project_version']=100
        if kind=='rehashed':d['payload_sha256']=digest(json.dumps(d['payload'],ensure_ascii=False).encode())
    p=tmp/'bad.json';p.write_text(json.dumps(d,ensure_ascii=False),encoding='utf-8')
    with pytest.raises(ValueError):verify_publication(w,bundle_file=str(p))


def test_pinned_hash_and_project_mismatch_rejected(formal):
    w,_,_,b,_=formal;ref=verify_publication(w,bundle_id=b.bundle_id).reference
    with pytest.raises(ValueError):verify_publication(w,reference=ref.model_copy(update={'payload_sha256':'0'*64}))
    with pytest.raises(ValueError):verify_publication(w.model_copy(update={'m1_project_id':'different'}),bundle_id=b.bundle_id)


def test_missing_database_never_created(tmp_path):
    db=tmp_path/'missing.sqlite';w=Workspace(workspace_id='ui',name='missing',m1_database=str(db))
    with pytest.raises(ValueError):verify_publication(w,bundle_id='known')
    assert not db.exists()


def test_explicit_reference_exclusive_and_strict_history(formal):
    w,_,_,b,_=formal
    with pytest.raises(ValueError):verify_publication(w)
    with pytest.raises(ValueError):verify_publication(w,bundle_id=b.bundle_id,bundle_file='x')
    with pytest.raises(TypeError):verify_publication(w,bundle_id=b.bundle_id,historical='false')


def test_known_id_only_does_not_enumerate_database(formal,monkeypatch):
    from modules.module1_basic_data.repositories import SQLiteRepository
    w,_,_,b,_=formal
    # No list API is needed; fail if accidental record enumeration is added.
    def forbidden(*args,**kwargs):raise AssertionError('database enumeration prohibited')
    monkeypatch.setattr(SQLiteRepository,'list_records',forbidden,raising=False)
    assert verify_publication(w,bundle_id=b.bundle_id).formal_eligible


def test_synthetic_quality_cannot_be_laundered_in_json(tmp_path):
    db=tmp_path/'s.sqlite';svc,_,b=graph(db)
    try:
        d=b.model_dump(mode='json');d['payload']['quality_status']='formal'
        p=tmp_path/'forged.json';p.write_text(json.dumps(d),encoding='utf-8')
        w=Workspace(workspace_id='w',name='software test',m1_database=str(db))
        with pytest.raises(ValueError):verify_publication(w,bundle_file=str(p))
    finally:svc.repository.close()


def test_corrupt_database_fails_without_changes(tmp_path):
    p=tmp_path/'not-a-database.sqlite';p.write_bytes(b'not SQLite')
    w=Workspace(workspace_id='w',name='test',m1_database=str(p))
    with pytest.raises(ValueError):verify_publication(w,bundle_id='known')
    assert p.read_bytes()==b'not SQLite'
