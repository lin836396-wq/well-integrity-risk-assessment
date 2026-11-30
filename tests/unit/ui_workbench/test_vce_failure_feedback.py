import pytest
from types import SimpleNamespace
from test_fire_linked_controls import app,ctx,prepare_linked
from services.flammable_volume import M3VceLinkError
from leak_risk_desktop.fire_adapter import FireSceneStore

def test_current_unsaved_center_is_saved_and_bound_to_request(ctx,monkeypatch):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w);p.add_point()
    for col,value in zip((2,3,4),(125.,235.,0.)):p.points.item(0,col).setText(str(value))
    p.editors['source_x_m'].setText('123.456');p.editors['source_y_m'].setText('234.567')
    monkeypatch.setattr(w,'start_task',lambda *args:None)
    task=p.run_linked();request=w.trial_runs().request(task)
    assert request['options']['explosion_source_x_m']==123.456
    assert request['options']['explosion_source_y_m']==234.567
    assert request['metadata']['input_origin']=='auto_saved_current_editor'
    ref=request['metadata']['saved_scene_ref']
    body=next(b for r,b in FireSceneStore(w.session).items() if r.artifact_id==ref['artifact_id'])
    assert body['revision']==request['metadata']['scene_revision']
    assert body['inputs']['source_x_m']==123.456
    p._active_task=None;p._set_running(False)

def test_preflight_reason_is_local_and_no_task_is_submitted(ctx,monkeypatch):
    w,_,_=ctx;p=w.fire_page;prepare_linked(p,w)
    def bad():raise ValueError('等效爆炸中心X或Y没有写入计算输入。')
    monkeypatch.setattr(p,'prepare_legacy_link',bad)
    before=len(w.trial_runs().list())
    with pytest.raises(ValueError):p.run_linked()
    assert p.failure_detail.text()=='等效爆炸中心X或Y没有写入计算输入。'
    assert not p.failure_detail.isHidden() and p.failure_detail.wordWrap()
    assert '顶部' not in p.note.text() and len(w.trial_runs().list())==before
    assert p.start_button.isEnabled()

@pytest.mark.parametrize('kind',['link','cloud'])
def test_worker_failure_shows_complete_local_reason(ctx,kind):
    w,_,_=ctx;p=w.fire_page;p._active_task='failed'
    p._active_owner=(str(w.session.path),w.session.document.workspace_id)
    reason='可燃云体积为空，无法进行蒸气云爆炸计算。'
    p.finish_task(SimpleNamespace(task='failed',runs=w.trial_runs()),
        ({'kind':kind,'metadata':{},'created_at':'2026-10-27'}, {'status':'failed','message':reason}))
    assert p.failure_detail.text()==reason and not p.failure_detail.isHidden()
    assert p.start_button.isEnabled() and p._active_task is None

def test_no_lfl_region_error_is_actionable_chinese(ctx):
    w,_,_=ctx;p=w.fire_page
    p.show_calculation_failure(M3VceLinkError('no_flammable_volume','module3_domain','English internal exception'))
    assert '混合气体可燃下限' in p.failure_detail.text() and 'English' not in p.failure_detail.text()

def test_manual_edit_after_base_adoption_keeps_audit_but_changes_source(ctx):
    from test_fire_linked_controls import fill
    w,_,_=ctx;p=w.fire_page;fill(p,'vce');p.adopt_base_leak()
    trace=p.center_state['base_adoption'].copy()
    p.editors['source_x_m'].setText('321.5');p.center_coordinate_edited()
    assert p.center_state['source']=='手动指定'
    assert p.center_state['base_adoption']==trace

@pytest.mark.parametrize('volume',[None,0,-1,float('nan'),float('inf'),True])
def test_missing_or_invalid_integral_volume_is_rejected(tmp_path,monkeypatch,volume):
    import json
    from test_fire_linked_controls import links
    from services.mixture_flammability import mixture_limits
    from leak_risk_desktop.vce_center_state import read_integral
    from leak_risk_desktop import flammable_projection
    snapshot=links.linked_snapshot();limits=mixture_limits(snapshot.components)
    request=dict(kind='cloud',inputs=dict(snapshot=snapshot.model_dump(mode='json')),metadata={})
    folder=tmp_path/'integral';folder.mkdir()
    summary=dict(flammability_dataset_version=limits.dataset_version,lfl_vol_percent=limits.lfl_vol_percent,
                 ufl_vol_percent=limits.ufl_vol_percent,total_flammable_volume_m3=volume)
    (folder/'result.json').write_text(json.dumps(dict(summary=summary)),encoding='utf-8')
    runs=SimpleNamespace(root=tmp_path,read=lambda t:(request,dict(status='succeeded')))
    monkeypatch.setattr(flammable_projection,'load_projection',lambda *a:({},None))
    import math
    reason='非法JSON数值' if isinstance(volume,float) and not math.isfinite(volume) else '可燃云体积缺失或不是有限正数'
    with pytest.raises(ValueError,match=reason):read_integral(runs,'integral',request)
