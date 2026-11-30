"""Release gates: V211 exposes only the integrated wind-rose risk workflow."""
from types import SimpleNamespace
import copy
import pytest
from common import feature_flags as flags
from test_risk_v14_editor import app,ctx,base_ctx,generate,sources

def test_release_policy():
    enabled={k for k,v in vars(flags).items() if k.isupper() and v is True}
    assert enabled=={'SOFTWARE_RENAME','WIND_ROSE_RISK'}
    from leak_risk_desktop import SYSTEM_NAME
    assert SYSTEM_NAME==flags.SYSTEM_NAME

@pytest.mark.parametrize('target', ['weather_dialog','overlay','image'])
def test_disabled_services_fail_before_read_or_write(target,tmp_path):
    if target=='weather_dialog':
        from leak_risk_desktop.weather_batch_dialog import open_weather_batch
        invoke=lambda:open_weather_batch(None)
    elif target=='overlay':
        from services.event_overlay import overlay_events
        invoke=lambda:overlay_events(None)
    else:
        from leak_risk_desktop.result_image import export_figure
        invoke=lambda:export_figure(None,tmp_path/'blocked.png')
    with pytest.raises(ValueError,match='未开放'):invoke()
    assert not list(tmp_path.iterdir())

def test_ui_entry_points_and_no_new_preferences(ctx,app):
    from PySide6.QtWidgets import QPushButton
    from leak_risk_desktop.risk_workspace import load_editor
    w,path,_=ctx
    for page in range(1,7):w.navigate(page);app.processEvents()
    texts={b.text() for b in w.findChildren(QPushButton)}
    assert not texts & {'多气象批算','叠加计算','导出当前图片','导出当前结果图片'}
    assert '导入风玫瑰并计算风险' in texts
    assert w.risk_page.tabs.count()==4
    assert not hasattr(w.risk_page,'integrated_results')
    w.results_framework.tabs.setCurrentIndex(3);app.processEvents()
    page=w.results_framework.risk_results_page
    assert set(page.layers)=={'show_population','show_targets','show_cloud','show_contours'}
    before=copy.deepcopy(load_editor(w.session))
    page.persist_display()
    assert load_editor(w.session)==before and 'result_display' not in before
    w.navigate(5);generate(w.risk_page,app);w.risk_page.save()
    assert 'result_display' not in load_editor(w.session)
    assert {'全选','取消全选'} <= texts
    w.risk_page.select_scenarios('all')
    assert all(r.get('selected') for r in w.risk_page._rows)
    w.risk_page.select_scenarios('none')
    assert w.risk_page.selection_count.text()=='已选0个场景'
    assert not (path.with_suffix('.internal_runs')/'.weather_batches').exists()

def test_disabled_hover_and_legend_do_not_read_results(app):
    from leak_risk_desktop.risk_map import RiskMap
    from leak_risk_desktop.m6_risk import RiskResultsPage
    from leak_risk_desktop.map_theme import add_object_legend
    assert RiskMap.hover_text(None,0,0)==''
    assert RiskResultsPage.fn_hover(None,None) is None
    assert add_object_legend(None) is None

def test_name_and_about(ctx,app,monkeypatch):
    from PySide6.QtWidgets import QDialog,QLabel
    w,_,_=ctx
    assert flags.SYSTEM_NAME in w.windowTitle() and 'V0.5.79' in w.windowTitle()
    assert 'V0.5.79' in w.findChild(QLabel,'SidebarFootnote').text()
    seen=[]
    monkeypatch.setattr(QDialog,'exec',lambda dialog:seen.extend(x.text() for x in dialog.findChildren(QLabel)))
    w.show_project_info()
    assert flags.SYSTEM_NAME in seen
    assert not any('井站含硫天然气泄漏后果与风险评价系统' in x for x in seen)
