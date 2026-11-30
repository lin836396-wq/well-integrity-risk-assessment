"""Bounded UI caches may reuse only already verified immutable artifacts."""
from collections import OrderedDict
import os
from types import SimpleNamespace

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from leak_risk_desktop import trial_service
from leak_risk_desktop.trial_service import TrialRuns, LANE, put, raw, sha
from leak_risk_desktop.vce_field import VceFieldStore


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def _completed_run(root):
    runs=TrialRuns.__new__(TrialRuns);runs.root=root;runs.owner='project-one'
    runs._list_row_cache=OrderedDict();runs._request_cache=OrderedDict();runs._read_cache=OrderedDict()
    task='a'*32;folder=root/task;folder.mkdir()
    payload={'kind':'m4','model':'vce','inputs':{},'options':{},'metadata':{}}
    request=dict(version=LANE,workspace_id=runs.owner,task_id=task,
                 created_at='2026-10-25T00:00:00+00:00',content_sha256=sha(raw(payload)),**payload)
    put(folder/'request.json',request)
    put(folder/'binding.json',{'request_sha256':sha((folder/'request.json').read_bytes())})
    artifact=folder/'result.json';artifact.write_bytes(b'checked result')
    put(folder/'state.json',{'status':'succeeded','files':{'result.json':sha(artifact.read_bytes())}})
    return runs,task,artifact


def test_direct_read_reuses_only_unchanged_fully_verified_artifacts(tmp_path,monkeypatch):
    runs,task,artifact=_completed_run(tmp_path)
    hashes=[];original=trial_service.file_sha
    monkeypatch.setattr(trial_service,'file_sha',lambda path:(hashes.append(path),original(path))[1])
    assert runs.read(task)[1]['status']=='succeeded'
    first=len(hashes)
    assert hashes == [artifact]
    assert runs.read(task)[1]['status']=='succeeded'
    assert len(hashes)==first  # request and result were already fully checked

    old=artifact.stat().st_mtime_ns
    artifact.write_bytes(b'changed result')
    os.utime(artifact,ns=(old+1_000_000_000,old+1_000_000_000))
    assert runs.read(task)[1]['status']=='unavailable'
    assert len(hashes)>first


def test_streamed_save_preserves_exact_bytes(tmp_path):
    value={'中文':[1,2.5,None,{'large':list(range(1000))}]}
    path=tmp_path/'saved.json';put(path,value)
    assert path.read_bytes()==raw(value)


def test_catalogue_reuses_full_request_after_small_lru_eviction(tmp_path, monkeypatch):
    runs, task, artifact = _completed_run(tmp_path)
    runs.list()
    runs._request_cache.clear(); runs._read_cache.clear()
    hashes=[]; original=trial_service.sha
    monkeypatch.setattr(trial_service,'sha',lambda value:(hashes.append(len(value)),original(value))[1])
    assert runs.read(task)[1]['status']=='succeeded'
    assert hashes == []
    artifact.write_bytes(b'corrupt')
    assert runs.read(task)[1]['status']=='unavailable'


@pytest.mark.parametrize('status', ['failed', 'cancelled'])
def test_terminal_catalogue_cache_retains_state_and_invalidates(tmp_path, monkeypatch, status):
    runs, task, artifact = _completed_run(tmp_path)
    state = tmp_path/task/'state.json'
    state.write_bytes(raw(dict(status=status, message='terminal')))
    assert runs.list()[0][2]['status'] == status
    runs._request_cache.clear()
    original = runs.request
    calls = []
    monkeypatch.setattr(runs, 'request', lambda task: (calls.append(task), original(task))[1])
    assert runs.list()[0][2]['status'] == status
    assert not calls
    state.write_bytes(raw(dict(status='failed', message='updated terminal state')))
    assert runs.list()[0][2]['message'] == 'updated terminal state'
    assert calls == [task]


def test_link_catalogue_does_not_retain_concentration_arrays(tmp_path):
    runs,task,artifact=_completed_run(tmp_path)
    folder=tmp_path/task
    payload=dict(kind='link',model='steady_vce',inputs={'snapshot':{'stability_class':'D'},
        'result':{'concentrations':[1,2,3]}},options={},metadata={})
    request=dict(version=LANE,workspace_id=runs.owner,task_id=task,
                 created_at='2026-10-25',content_sha256=sha(raw(payload)),**payload)
    (folder/'request.json').write_bytes(raw(request))
    (folder/'binding.json').write_bytes(raw({'request_sha256':sha(raw(request))}))
    assert runs.list()[0][1]['inputs']=={'snapshot':{'stability_class':'D'}}
    assert runs.list()[0][1]['inputs']=={'snapshot':{'stability_class':'D'}}
    assert runs.describe(task)['inputs']=={'snapshot':{'stability_class':'D'}}
    assert runs.request(task)['inputs']['result']=={'concentrations':[1,2,3]}


def test_vce_projection_cache_is_bounded_and_stamp_sensitive(tmp_path,monkeypatch):
    project=tmp_path/'project.json';project.write_text('{}',encoding='utf-8')
    task='b'*32;folder=tmp_path/'runs'/task;folder.mkdir(parents=True)
    for name in ('request.json','binding.json','state.json','result.json','flammable_projection.json'):
        (folder/name).write_text(name,encoding='utf-8')
    runs=SimpleNamespace(root=tmp_path/'runs',path=project,owner='project-one',
                         _file_stamp=TrialRuns._file_stamp)
    store=VceFieldStore(runs);calls=[]
    import leak_risk_desktop.flammable_projection as projection
    monkeypatch.setattr(projection,'load_projection',lambda *args:(calls.append(task) or ({'cells':1},'ok')))
    monkeypatch.setattr(projection,'cell_geometry',lambda data:('geometry',data['cells']))
    request={}
    assert store.load_projection(task,request)[2]==('geometry',1)
    assert store.load_projection(task,request)[2]==('geometry',1)
    assert calls==[task]
    target=folder/'flammable_projection.json';old=target.stat().st_mtime_ns
    target.write_text('changed',encoding='utf-8');os.utime(target,ns=(old+1_000_000_000,old+1_000_000_000))
    store.load_projection(task,request)
    assert calls==[task,task]


def test_risk_display_burst_is_coalesced_to_one_draw(app,monkeypatch):
    from leak_risk_desktop.m6_risk import RiskResultsPage
    page=RiskResultsPage(SimpleNamespace())
    page.resize(900,600);page.show();app.processEvents();calls=[]
    page.result=object();monkeypatch.setattr(page.map,'draw',lambda *args,**kwargs:calls.append('draw'))
    monkeypatch.setattr(page,'persist_display',lambda:calls.append('persist'))
    try:
        for _ in range(20):page._schedule_map_refresh()
        assert calls==[]
        QTest.qWait(80);app.processEvents()
        assert calls==['draw','persist']
    finally:
        page.close();page.deleteLater();app.processEvents()
