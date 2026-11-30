import copy
import pytest
from test_risk_v14_editor import ctx,base_ctx,app,click,generate
from leak_risk_desktop.risk_workspace import load_editor
from modules.module5_risk.independent_grid import RiskGridConfig,MAX_RISK_CELLS

@pytest.mark.parametrize('spacing,count',[(1,953540),(5,38364)])
def test_gaoshi_grid_capacity(ctx,spacing,count):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;p.initialize()
    # Geometry capacity is independent from this fixture's smaller base map.
    c=p.context
    import json
    grid=RiskGridConfig(grid_id='test',revision=1,project_id=w.session.document.workspace_id,
        region_id=c.region_id,region_version=c.version,crs_definition=json.dumps(c.crs),
        xmin=0,xmax=1390,ymin=0,ymax=686,dx=spacing,dy=spacing,confirmed=True)
    assert grid.count==count
    with pytest.raises(ValueError,match='超过'):
        RiskGridConfig.model_validate(dict(grid.model_dump(),dx=.5,dy=.5))

def test_resize_buttons_save_reopen_and_request_uses_new_grid(ctx,app):
    w,path,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    for spacing,count in ((1,10000),(5,400)):
        old=p.config;original=old.model_dump_json()
        p.grid_fields['dx'].setText(str(spacing));p.grid_fields['dy'].setText(str(spacing))
        click(p,'生成风险网格',app)
        assert p.config.count==count and p.config.revision==old.revision+1
        assert p.map.grid==p.config and '已应用' in p.grid_feedback.text()
        click(p,'保存风险设置',app)
        stored=load_editor(w.session)['regions'][p.key]['grid']
        assert stored['dx']==stored['dy']==spacing and old.model_dump_json()==original
        assert not p.dirty
        # Request construction requires an explicitly selected, configured consequence.
        from test_risk_scenario_editor import populate
        populate(p)
        p._rows[0].update(frequency='1e-5',weather_probability='1',wind_probability='1',
                          immediate_probability='.2',delayed_probability='.25')
        p.sources.cellWidget(0,0).setChecked(True)
        args=p.request_arguments()
        assert args[1]==p.config and args[1].definition()[0].grid_version==str(p.config.revision)
        w.save_project();w.open_project(str(path));w.navigate(5);p=w.risk_page
        assert p.config.dx==p.config.dy==spacing and p.config.count==count

def test_large_ui_grid_generation_no_old_geometry(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;p.initialize()
    p.grid_fields['dx'].setText('1');p.grid_fields['dy'].setText('1')
    click(p,'生成风险网格',app)
    assert p.config.count==500000 and p.map.grid==p.config
    assert p.config.count<=MAX_RISK_CELLS
    p.grid_fields['dx'].setText('5');p.grid_fields['dy'].setText('5')
    click(p,'生成风险网格',app)
    assert p.config.count==20000 and p.config.dx==p.config.dy==5
    assert 'X 5 m' in p.grid_feedback.text()

def test_invalid_size_preserves_grid_and_has_local_reason(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app);old=p.config
    for value in ('0','-1','nan','.00001'):
        p.grid_fields['dx'].setText(value);click(p,'生成风险网格',app)
        assert p.config==old and p.map.grid==old
        assert '生成未完成' in p.grid_feedback.text()
        assert p.grid_fields['dx'].text()==value

def test_save_does_not_claim_pending_size_applied(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app);p.save()
    original=copy.deepcopy(load_editor(w.session));p.grid_fields['dx'].setText('5');p.mark_dirty()
    click(p,'保存风险设置',app)
    assert p.dirty and load_editor(w.session)==original
    assert '先生成风险网格' in p.note.text()

def test_equal_sizes_do_not_create_duplicate_revision(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app);old=p.config
    p.grid_fields['dx'].setText('50.000');click(p,'生成风险网格',app)
    assert p.config==old
