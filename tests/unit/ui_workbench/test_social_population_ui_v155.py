import copy
import pytest
from types import SimpleNamespace
from test_risk_v14_editor import ctx,app,generate,base_ctx
from leak_risk_desktop.m1_population import PopulationTargetManager
from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
from leak_risk_desktop.project_transfer import export_project,import_project
from leak_risk_desktop.risk_workspace import load_editor
from leak_risk_desktop.workspace import WorkspaceSession

def test_saved_target_count_mode_refresh_and_package(ctx,app,tmp_path):
    w,path,a=ctx;manager=PopulationTargetManager(w.session)
    t=manager.save_target(region_id=a.aggregate_id,region_version=a.version,name='独立目标50',
        geometry=LocalGeometry(shape='point',points=(LocalPoint(x_m=20,y_m=30),)),
        category='高度敏感防护目标',evaluation_height_m=0.,capacity_people=50,population_inclusion='not_included_separate')
    w.navigate(5);p=w.risk_page;generate(p,app)
    assert p.targets[0].population_count==50
    assert p.targets[0].population_inclusion=='not_included_separate'
    assert '50人' in p.target_table.item(0,7).text()
    assert p.targets[0].facility_status is None
    p.save();saved=copy.deepcopy(p.export_editor())
    package=export_project(path,tmp_path/'人口包.wsrproject',risk_editor_state=saved)
    new=import_project(package,tmp_path/'重新打开')
    session=WorkspaceSession();session.open(new)
    assert load_editor(session)==saved
    manager.save_target(region_id=a.aggregate_id,region_version=a.version,name=t.name,geometry=t.geometry,
        category=t.category,evaluation_height_m=0.,capacity_people=60,population_inclusion='uncertain_confirm_later',
        target_id=t.target_id,version=t.version,expected_etag=t.etag)
    p.reload()
    assert p.targets[0].population_count==60 and p.targets[0].population_inclusion=='uncertain_confirm_later'
    assert p.targets[0].population_source_version!=saved['regions'][p.key]['targets'][0]['population_source_version']
    p.dirty=False

@pytest.mark.parametrize('persist_new_state', [False, True])
def test_completed_new_result_preferred_only_once(ctx,app,monkeypatch,persist_new_state):
    from common import feature_flags
    # V191 explicitly disables V190 result_display writes. The one-shot
    # in-memory preference remains active in both release modes.
    monkeypatch.setattr(feature_flags,'NEW_LAYER_PERSISTENCE',persist_new_state)
    w,path,a=ctx;w.navigate(5);p=w.risk_page;generate(p,app);p.save()
    worker=SimpleNamespace(task='new-risk',runs=SimpleNamespace(path=w.session.path,owner=w.session.document.workspace_id))
    p._task=worker.task
    p.finish_task(worker,({},dict(status='partial',message='已汇总社会风险，IR部分覆盖')))
    assert w._m5_preferred_task=='new-risk'
    saved=load_editor(w.session)
    if persist_new_state:
        assert saved['result_display']['selected_task']=='new-risk'
    else:
        assert 'result_display' not in saved
    reopened=WorkspaceSession();reopened.open(path)
    assert load_editor(reopened)==saved
    p.dirty=False
