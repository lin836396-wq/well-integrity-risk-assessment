import copy
import pytest
from test_fire_linked_controls import ctx,app,prepare_linked
from test_multicomponent_fire_ui import set_multi
from leak_risk_desktop.gas_compatibility import request_compatibility,GasCompatibilityError
from leak_risk_desktop.vce_source import current_sources
from leak_risk_desktop.scenario_sources import ScenarioSourceCatalog,gas_components

def test_changed_gas_is_visible_before_click_and_blocked_once(ctx,app):
    w,path,_=ctx;p=w.fire_page;task=prepare_linked(p,w);p.add_point()
    old=w.trial_runs().request(task);assert request_compatibility(w.session,old).status=='compatible'
    set_multi(w,p);p.refresh_steady_sources()
    assert '历史结果｜采用旧组分' in p.steady.currentText()
    assert not p.gas_actions.isHidden() and 'CH₄' in p.failure_detail.text()
    n=len(w.trial_runs().list());w.safe(p.run_linked)
    assert len(w.trial_runs().list())==n and p._active_task is None
    assert not w._active_notices.get(4) and p.note.text()==''
    assert p.stage.text().count('CH₄')==0
    # Persistence is derived from unchanged historical input and saved M1.
    from leak_risk_desktop.workspace import WorkspaceSession
    s=WorkspaceSession();s.open(path)
    assert request_compatibility(s,old).status=='mismatch'
    assert w.trial_runs().request(task)==old

def test_new_compatible_task_selected_old_kept_and_no_cross_binding(ctx):
    w,_,_=ctx;p=w.fire_page;oldtask=prepare_linked(p,w);runs=w.trial_runs();old=runs.request(oldtask)
    gas=set_multi(w,p);snapshot=copy.deepcopy(old['inputs']);snapshot['components']=gas_components(gas)
    newtask=runs.submit('m3',old['model'],snapshot,old.get('options'),old['metadata']);runs.execute(newtask)
    assert runs.read(newtask)[1]['status']=='succeeded'
    p.refresh_steady_sources();assert p.steady.currentData()==newtask and p.gas_actions.isHidden()
    assert runs.read(oldtask)[1]['status']=='succeeded' # history status not overwritten
    q=runs.request(newtask)
    assert q['metadata']['gas_physical_identity']['sha256']
    for key in ('workspace','station','region'):
        foreign=copy.deepcopy(q)
        if key=='workspace':foreign['workspace_id']='foreign'
        else:
            ref=next(r for r in foreign['metadata']['source_records'] if r['source_type']=='m1_region_selection')
            ref['station_id' if key=='station' else 'record_id']='foreign'
        assert request_compatibility(w.session,foreign,p.region.currentData(),p.well.currentData()).status=='unverifiable'
    missing=copy.deepcopy(q);missing['inputs'].pop('components')
    assert request_compatibility(w.session,missing).status=='unverifiable'

def test_stale_snapshot_submit_rejected_even_when_old_ui_marked_local(ctx,monkeypatch,tmp_path):
    from types import SimpleNamespace as NS
    from leak_risk_desktop import trial_service as service
    from leak_risk_desktop.trial_service import raw
    w,_,_=ctx;p=w.fire_page;task=prepare_linked(p,w);runs=w.trial_runs();old=runs.request(task)
    set_multi(w,p)
    records=copy.deepcopy(old['metadata']['source_records'])
    records.append(dict(source_type='m1_gas_composition',scene_local_adjustment=True))
    scenario=NS(calculation_mode=old['model'],scenario_name='old gas',scenario_id=old['inputs']['scenario_id'],
        scenario_version=old['inputs']['scenario_version'],upstream_records=records)
    path=tmp_path/'old-snapshot.json';path.write_bytes(raw(old['inputs']))
    item=NS(kind='snapshot',document=NS(scenario=scenario,execution_configuration=None),native=NS(path=path))
    monkeypatch.setattr(service,'TrialScenarioWorkspace',lambda s:NS(load=lambda ref:item,validate=lambda doc:NS(can_snapshot=True)))
    monkeypatch.setattr(service.APP,'create_execution_options',lambda *a:{})
    n=len(runs.list())
    with pytest.raises(ValueError,match='重新采用当前.*气质'):
        runs.submit_scenario(NS(model_dump=lambda **k:{}))
    assert len(runs.list())==n
