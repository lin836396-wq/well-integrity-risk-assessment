from types import SimpleNamespace
from test_risk_v14_editor import ctx,base_ctx,app
from leak_risk_desktop.m6_risk import RiskResultsPage,result_status_lines
from leak_risk_desktop.latest_results import state_text
from leak_risk_desktop.trial_service import risk_completion_notice


def test_personal_risk_unknown_mask_has_no_square_overlay_or_canvas_note(app):
    from matplotlib.collections import PolyCollection
    from leak_risk_desktop.risk_map import RiskMap
    from modules.module5_risk.independent_grid import RiskGridConfig
    grid=RiskGridConfig(grid_id='G',revision=1,project_id='P',region_id='R',region_version=1,
        crs_definition='LOCAL_METRE',xmin=0,xmax=30,ymin=0,ymax=30,dx=15,dy=15,
        height_m=0,confirmed=True)
    values={'cell:0:0':1e-6,'cell:0:1':None,'cell:1:0':2e-7,'cell:1:1':0.0}
    m=RiskMap(show_tool_row=False);m.smooth_risk=False;m.set_data(None,grid,values);app.processEvents()
    try:
        assert not any(isinstance(c,PolyCollection) and len(c.get_paths())==1 for c in m.ax.collections)
        assert not any('后果未知，未按零风险处理' in t.get_text() for t in m.ax.texts)
        assert m.values['cell:0:1'] is None
    finally:m.close();m.deleteLater();app.processEvents()

def test_smooth_personal_risk_fill_uses_continuous_threshold_boundary(app):
    from matplotlib.contour import QuadContourSet
    from leak_risk_desktop.risk_map import RiskMap
    from modules.module5_risk.independent_grid import RiskGridConfig
    grid=RiskGridConfig(grid_id='G',revision=1,project_id='P',region_id='R',region_version=1,
        crs_definition='LOCAL_METRE',xmin=0,xmax=105,ymin=0,ymax=105,dx=15,dy=15,
        height_m=0,confirmed=True)
    values={}
    for pid,x0,x1,y0,y1 in grid.cells():
        x=(x0+x1)/2;y=(y0+y1)/2
        values[pid]=1e-6*__import__('math').exp(-((x-52.5)**2+(y-52.5)**2)/950)
    original=values.copy();m=RiskMap(show_tool_row=False);m.resize(720,480)
    m.set_data(None,grid,values);app.processEvents();m.canvas.draw()
    try:
        assert m.display_method=='convex_kernel'
        assert isinstance(m.cloud_artist,QuadContourSet)
        assert len(m.fill_levels)>=96
        assert m.fill_levels[0]==m.colour_limits[0]
        assert values==original
    finally:m.close();m.deleteLater();app.processEvents()

def test_failed_latest_replaces_saved_success_and_clear_on_project_switch(ctx,app,monkeypatch):
    w,path,_=ctx;w.navigate(5)
    def record(task,date,status):
        return task,dict(kind='m5',model='risk_v14',created_at=date,metadata={'name':'风险'},
            workspace_id='P',inputs=dict(base=dict(selected_scenario_ids=['scene'],scenarios=[dict(scenario_id='scene',consequence_type='vce')]),
                independent_grid=dict(grid_id='G',region_id='R'))),dict(status=status,message='测试失败原因')
    rows=[record('old','2026-01-01','succeeded'),record('new','2026-01-02','failed')]
    def request(t):
        for task,r,s in rows:
            if task==t:return r
        raise FileNotFoundError(t)
    runs=SimpleNamespace(list=lambda:rows,request=request,
        read=lambda t:next((r,s) for task,r,s in rows if task==t))
    monkeypatch.setattr(w,'trial_runs',lambda:runs)
    w.risk_page.data={'regions':{},'result_display':{'selected_task':'old'}}
    p=RiskResultsPage(w)
    try:
        p.reload();assert p.records.count()==1 and p.records.currentData()=='new'
        assert p.result is None and '测试失败原因' in p.summary.text()
        p.reload();assert p.records.currentData()=='new'
        rows.clear();p.reload();assert p.records.count()==0 and p.result is None
    finally:p.close();p.deleteLater();app.processEvents()

def test_partial_state_does_not_hide_completed_social_result():
    result=SimpleNamespace(individual_risk=tuple([SimpleNamespace(risk_a_inv=1e-8)]*13682+[SimpleNamespace(risk_a_inv=None)]*10),
        scenario_fatalities=(SimpleNamespace(population_in_scope=55.),),societal_quality_status='SCREENING_ONLY',judgement_status='NOT_JUDGED')
    lines=result_status_lines(SimpleNamespace(result=result),())
    assert lines==('人口计入：当前55人已完整计入','社会风险计算：已完成',
        '个人风险覆盖：13,682个有效位置、10个未知位置','评价资格：仅供筛查，未进行正式标准判定')
    assert state_text(dict(status='partial',message='社会风险场景死亡人数已汇总；个人风险未知覆盖保留'))=='个人风险部分覆盖 · 社会风险已完成'

def test_risk_completion_notice_separates_completed_social_and_unknown_ir():
    rr=dict(individual_risk=[dict(risk_a_inv=1e-8)]*13682+[dict(risk_a_inv=None)]*10,
        scenario_fatalities=[dict(expected_fatalities=.216886)],societal_quality_status='SCREENING_ONLY',issues=[])
    stage,message=risk_completion_notice(rr)
    assert stage=='计算完成'
    assert message=='计算完成：社会风险已生成；个人风险有10个位置后果未知，详见结果页。\n用途：仅供所选场景筛查，判定资格见结果页。'

def test_risk_completion_notice_does_not_upgrade_missing_social_inputs():
    rr=dict(individual_risk=[dict(risk_a_inv=0.)],scenario_fatalities=[dict(expected_fatalities=None)],
        societal_quality_status='INVALID',issues=[dict(code='population_incomplete')])
    stage,message=risk_completion_notice(rr)
    assert stage=='计算结束（存在未完成项）'
    assert '人口资料待确认1项' in message and '社会风险已生成' not in message

def test_personal_risk_map_uses_one_shared_bottom_operation_row(ctx,app):
    w,_,_=ctx
    p=RiskResultsPage(w);p.resize(1200,700);p.show();app.processEvents()
    try:
        # Current baseline also has a region-type legend; neither widget is a tool row.
        assert p.map.layout().count()==2
        assert p.map.layout().itemAt(0).widget() is p.map.canvas
        assert p.map.layout().itemAt(1).widget() is p.map.type_legend
        assert p.map.fit_button.parentWidget() is not p.map
        assert p.tabs.widget(0).layout().count()==2  # splitter + one shared bottom row
        p.ir_panel_toggles['场景/图层'].setChecked(False)
        p.ir_panel_toggles['风险摘要'].setChecked(False)
        app.processEvents()
        assert p.ir_controls.isHidden() and p.ir_summary_scroll.isHidden()
    finally:p.close();p.deleteLater();app.processEvents()
