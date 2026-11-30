"""P0-A outer index tests; unique module name avoids legacy pytest collisions."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from leak_risk_desktop.workspace import (Workspace,WorkspaceError,WorkspaceSession,
    WorkspaceStore,parse_workspace,digest,PublicationRef)


def saved(tmp_path):
    s=WorkspaceSession();s.create('井口工作区');s.save(tmp_path/'project.json');return s


def test_create_save_restart_and_revision(tmp_path):
    s=saved(tmp_path);original=s.document;raw=s.path.read_bytes()
    assert s.state=='saved' and not s.dirty and '井口' in raw.decode('utf-8')
    reopened=WorkspaceSession();reopened.open(s.path)
    assert reopened.document==original and reopened.disk_hash==digest(raw)
    reopened.revise(name='修订工作区');assert reopened.dirty
    reopened.save();again=WorkspaceSession();again.open(s.path)
    assert again.document.name=='修订工作区' and again.document.workspace_id==original.workspace_id


def test_reopen_in_separate_python_process(tmp_path):
    s=saved(tmp_path)
    script="import sys;sys.path.insert(0,sys.argv[1]);from leak_risk_desktop.workspace import WorkspaceSession;s=WorkspaceSession();s.open(sys.argv[2]);print(s.document.workspace_id)"
    p=subprocess.run([sys.executable,'-B','-c',script,str(Path(__file__).parents[3]/'src'),str(s.path)],capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    assert p.stdout.strip()==s.document.workspace_id


def test_import_headless_does_not_import_qt_or_solvers():
    script="import sys;sys.path.insert(0,sys.argv[1]);import leak_risk_desktop,leak_risk_desktop.workspace,leak_risk_desktop.publications;assert not any(k.startswith(('PySide6','modules.')) for k in sys.modules)"
    p=subprocess.run([sys.executable,'-B','-c',script,str(Path(__file__).parents[3]/'src')],capture_output=True,text=True)
    assert p.returncode==0,p.stderr


def test_readonly_session_does_not_write(tmp_path):
    s=saved(tmp_path);raw=s.path.read_bytes();s.open(s.path,readonly=True)
    with pytest.raises(WorkspaceError,match='readonly'):s.revise(name='不允许')
    with pytest.raises(WorkspaceError,match='readonly'):s.save()
    assert s.path.read_bytes()==raw and s.state=='readonly'


def test_readonly_file_detection_without_permission_changes(tmp_path,monkeypatch):
    s=saved(tmp_path)
    monkeypatch.setattr('leak_risk_desktop.workspace.read_only',lambda p:True)
    s.open(s.path);assert s.readonly


def test_write_failure_never_saved(tmp_path,monkeypatch):
    s=saved(tmp_path);raw=s.path.read_bytes();s.revise(name='未落盘')
    def fail(*args):raise PermissionError('test denied')
    monkeypatch.setattr(os,'replace',fail)
    with pytest.raises(WorkspaceError,match='write_failed'):s.save()
    assert s.state=='save_failed' and s.dirty and s.path.read_bytes()==raw
    assert not list(tmp_path.glob('.workspace-*'))


def test_failed_readback_never_saved(tmp_path,monkeypatch):
    s=WorkspaceSession();s.create('回读失败')
    def fail(*args):raise WorkspaceError('workspace_readback','path','test readback failure')
    monkeypatch.setattr(s.store,'load',fail)
    with pytest.raises(WorkspaceError):s.save(tmp_path/'new.json')
    assert s.saved is None and s.state=='save_failed' and s.dirty


def test_external_edit_detected_preserved(tmp_path):
    s=saved(tmp_path);p=s.path;p.write_bytes(p.read_bytes()+b' ');external=p.read_bytes();s.revise(name='编辑')
    with pytest.raises(WorkspaceError,match='conflict'):s.save()
    assert p.read_bytes()==external


def test_missing_open_and_missing_existing_save(tmp_path):
    s=WorkspaceSession()
    with pytest.raises(WorkspaceError,match='missing'):s.open(tmp_path/'absent.json')
    s=saved(tmp_path);s.path.unlink()  # this test's own temporary file only
    with pytest.raises(WorkspaceError,match='missing'):s.save()
    assert not s.path.exists()


def test_new_workspace_cannot_overwrite_any_existing_file(tmp_path):
    p=tmp_path/'existing.json';p.write_bytes(b'user owned')
    s=WorkspaceSession();s.create('新建')
    with pytest.raises(WorkspaceError,match='exists'):s.save(p)
    assert p.read_bytes()==b'user owned'


def test_new_workspace_preserves_file_created_during_publication(tmp_path, monkeypatch):
    from leak_risk_desktop import workspace
    publish = workspace.publish_new_file
    def compete(temporary, destination):
        destination.write_bytes(b'concurrent writer')
        publish(temporary, destination)
    monkeypatch.setattr(workspace, 'publish_new_file', compete)
    path = tmp_path / '竞争创建.json'
    session = WorkspaceSession()
    session.create('新建')
    with pytest.raises(WorkspaceError, match='workspace_exists'):
        session.save(path)
    assert path.read_bytes() == b'concurrent writer'
    assert not list(tmp_path.glob('.workspace-*'))


@pytest.mark.skipif(os.name != 'nt', reason='Windows rename semantics')
def test_new_workspace_works_without_hard_link_permission(tmp_path, monkeypatch):
    def unsupported(*args):
        raise PermissionError('hard links unavailable')
    monkeypatch.setattr(os, 'link', unsupported)
    created = saved(tmp_path)
    reopened = WorkspaceSession()
    reopened.open(created.path)
    assert reopened.document == created.document


def test_switch_clears_project_scoped_messages_and_references(tmp_path):
    s=saved(tmp_path);old=s.document.workspace_id;s.notify(2,'blocked','旧项目阻断')
    s.create('第二项目')
    assert s.document.workspace_id!=old and not s.messages
    assert not s.document.scenario_refs and not s.document.publications and not s.document.result_refs


@pytest.mark.parametrize('extra',({'approved':True},{'calculation_mode':'gaussian_briggs_v1.1'},{'schema_version':'unknown'},{'name':1},{'m1_database':'relative.db'}))
def test_index_rejects_forged_trust_unknown_schema_and_bad_types(extra):
    d=dict(workspace_id='work',name='工作区');d.update(extra)
    with pytest.raises(ValueError):Workspace(**d)


@pytest.mark.parametrize('raw',[b'{"workspace_id":"w","name":"a","name":"b"}',b'{"workspace_id":"w","name":NaN}',b'\xff'])
def test_strict_utf8_json(raw):
    with pytest.raises(WorkspaceError):parse_workspace(raw)


def test_immutable_and_copy_revalidated():
    w=Workspace(workspace_id='w',name='项目')
    with pytest.raises(ValueError):w.name='other'
    with pytest.raises(ValueError):w.model_copy(update={'name':True})
    with pytest.raises(ValueError):PublicationRef(bundle_id='b',project_id='p',project_version=True,payload_sha256='0'*64)


def test_unknown_selection_and_cross_project_rejected(tmp_path):
    with pytest.raises(ValueError):Workspace(workspace_id='w',name='p',selected_bundle_id='fake')
    ref=PublicationRef(bundle_id='b',project_id='foreign',project_version=1,payload_sha256='0'*64)
    with pytest.raises(ValueError):Workspace(workspace_id='w',name='p',m1_database=str(tmp_path/'db'),m1_project_id='p',publications=(ref,))


def test_failed_open_keeps_previous_context(tmp_path):
    s=saved(tmp_path);previous=s.document
    with pytest.raises(WorkspaceError):s.open(tmp_path/'missing')
    assert s.document==previous


def test_saved_draft_can_be_discarded(tmp_path):
    s=saved(tmp_path);before=s.document;s.revise(name='草稿');s.discard()
    assert s.document==before and not s.dirty


def test_discard_unsaved_workspace_returns_empty():
    s=WorkspaceSession();s.create('未保存');s.discard()
    assert s.document is None and not s.dirty and s.state=='empty'
