"""Scene-only label change; model identity and engineering inputs stay stable."""
from pathlib import Path
from PySide6.QtCore import Qt
from leak_risk_desktop.scenario_page import NAMES, DEGADIS_HELP
from leak_risk_desktop.scenario_workspace import DEGADIS, STEADY, TRANSIENT, loads
from leak_risk_desktop.trial_window import TrialMainWindow
from test_ui_trial import app, ctx, sources, parameters


def test_model_selector_uses_ids_and_retains_scope_notice(ctx, app):
    w, _, _ = ctx
    p = w.scenarios
    p.confirm_leave=lambda:'discard'
    assert DEGADIS == 'degadis_diagnostic_v0.1.2'
    assert NAMES == {STEADY:'稳态高斯', TRANSIENT:'有限持续动态烟羽', DEGADIS:'重气扩散'}
    index = p.mode.findData(DEGADIS)
    assert p.mode.itemText(index) == '重气扩散'
    assert p.mode.itemData(index, Qt.ItemDataRole.ToolTipRole) == DEGADIS_HELP
    p.dirty=False; p.select_mode(DEGADIS); p.new()
    assert p.mode.toolTip() == DEGADIS_HELP
    assert p.doc.scenario.calculation_mode == DEGADIS
    # A presentation string must never determine routing or scene identity.
    p.mode.setItemText(index, '测试显示文字')
    p.new()
    assert p.doc.scenario.calculation_mode == DEGADIS
    p.mode.setItemText(index, NAMES[DEGADIS]); p.dirty=False
    p.select_mode(STEADY)
    assert not p.mode.toolTip()


def test_degadis_scene_save_close_reopen_preserves_inputs(tmp_path, app):
    w, path, *_ = sources._build_project(tmp_path,app); p=w.scenarios
    p.dirty=False; p.select_mode(DEGADIS); p.new()
    p.doc=p.api.edit(p.doc, name='重气场景兼容测试', parameters=parameters(DEGADIS))
    p.render(); p.save(); w.save_project()
    saved=p.doc; values=loads(saved.scenario_json)['model_parameters']['values']
    assert p.mode.currentText() == '重气扩散'
    assert p.gas_table.rowCount()==0 and not p.gas_table.isEnabled()
    assert '不读取基础气质表' in p.gas_total.text()
    assert '重气扩散' in p.identity_text()
    assert any('重气扩散' in p.history.item(i).text() for i in range(p.history.count()))
    refs=[ref for ref,item,error in p.api.items() if item and item.document.scenario.scenario_id==saved.scenario.scenario_id]
    original={Path(ref.path):Path(ref.path).read_bytes() for ref in refs}
    sources._close(w,app)
    other=TrialMainWindow()
    try:
        assert other.open_project(str(path))
        q=other.scenarios; q.reload_history()
        for i in range(q.history.count()):
            if '重气场景兼容测试' in q.history.item(i).text():q.history.setCurrentRow(i);break
        else:raise AssertionError('saved scene missing')
        q.open_selected(); app.processEvents()
        assert q.doc.scenario.calculation_mode==DEGADIS
        assert q.mode.currentData()==DEGADIS and q.mode.currentText()=='重气扩散'
        assert q.mode.toolTip()==DEGADIS_HELP
        assert q.gas_table.rowCount()==0 and not q.gas_table.isEnabled()
        assert loads(q.doc.scenario_json)['model_parameters']['values']==values
        assert all(p.read_bytes()==b for p,b in original.items())
        other.save_project()
    finally:
        sources._close(other,app)


def test_original_degadis_dispatch_ignores_display_label(ctx,tmp_path,monkeypatch):
    from dataclasses import asdict
    from leak_risk_desktop.trial_service import TrialRuns
    from modules.module2_scenario.scenario import Module2Scenario
    from leak_risk_desktop.scenario_workspace import APP
    import modules.module3_dispersion.router as router
    import pytest
    w,path,_=ctx; values=parameters(DEGADIS)
    snapshot,_=APP.create_snapshot(Module2Scenario(calculation_mode=DEGADIS,scenario_name='入口测试',model_parameters={'values':values}))
    seen=[]
    class ReachedOriginalRouter(Exception):pass
    def probe(model, inputs, **kwargs):
        seen.append((model,asdict(inputs),type(kwargs['execution_options'])))
        raise ReachedOriginalRouter()
    monkeypatch.setattr(router,'route_module3',probe)
    options={key:str(tmp_path/key) for key in ('native_input_path','executable_directory','er1_path','er2_path')}
    with pytest.raises(ReachedOriginalRouter):
        TrialRuns(path)._compute(dict(kind='m3',model=DEGADIS,inputs=values,options=options),tmp_path)
    assert seen==[(DEGADIS,asdict(snapshot),router.DegadisDiagnosticRunOptions)]
