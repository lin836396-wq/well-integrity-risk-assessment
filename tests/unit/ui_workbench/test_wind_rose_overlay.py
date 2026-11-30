"""Saved weather-result integration; no dispersion or single-risk solves."""
from copy import deepcopy
from types import SimpleNamespace
import json
import math
import pytest
from test_saved_risk_overlay import saved
from leak_risk_desktop.saved_risk_overlay import candidates,combine


def rose():
    row=saved('rose')
    row.wind_rose=True;row.weather_count=48
    row.name='测试泄漏｜风玫瑰风险｜48 个天气分支'
    row.leaves=[];deaths=[]
    template=saved().fatalities[0]
    for i in range(48):
        sid=f'weather-{i}';n=i%6
        row.leaves.append(dict(parent='rose-parent',parent_name='测试泄漏',weather=f'met-{i}',
            kind='vce',sid=sid,source=f'source-{i}',annual=1e-6))
        deaths.append(template.model_copy(update={'scenario_id':sid,'physical_event_id':'rose-parent',
            'expected_fatalities':float(n),'fn_integer_fatalities':n,'annual_frequency':1e-6}))
    row.fatalities=tuple(deaths)
    return row


def test_complete_48_result_is_one_selectable_item_and_adds_saved_values():
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.saved_risk_overlay_dialog import SavedRiskOverlayDialog
    app=QApplication.instance() or QApplication([])
    a=rose();b=saved('independent',.002,7)
    panel=SavedRiskOverlayDialog(SimpleNamespace(session=SimpleNamespace(path='p',document=None,readonly=False)))
    try:
        panel.fill([a,b]);assert panel.table.rowCount()==2
        assert '48 个天气分支' in panel.table.item(0,0).text()
        assert panel.table.item(0,3).text()=='48'
        assert not panel.selected()
        panel.choose(False);assert panel.selected()==['rose','independent']
        panel.choose(True);assert not panel.selected()
        one=combine([a]);two=combine([a,b])
        assert one['values']==a.values
        assert two['values']=={k:math.fsum((a.values[k],b.values[k])) for k in a.values}
        fn={p.n_threshold:p.exceedance_frequency_a_inv for p in one['fn']}
        assert [fn[n] for n in (1,2,5,6)]==pytest.approx([40e-6,32e-6,8e-6,0])
        both={p.n_threshold:p.exceedance_frequency_a_inv for p in two['fn']}
        assert both[1]==pytest.approx(40e-6+.002) and both[7]==.002 and both[8]==0
        duplicate=saved('one-weather')
        duplicate.leaves=[deepcopy(a.leaves[12])]
        with pytest.raises(ValueError,match='重复事故分支.*测试泄漏'):
            combine([a,duplicate])
        duplicate.leaves[0]['source']='different-saved-version'
        with pytest.raises(ValueError,match='重复事故分支'):
            combine([a,duplicate])
        a.values['cell:0:0']=None
        assert combine([a,b])['values'] is None and combine([a,b])['fn'] is not None
        a.fatalities=(a.fatalities[0].model_copy(update={'expected_fatalities':None}),*a.fatalities[1:])
        assert combine([a])['fn'] is None
    finally:
        panel.deleteLater();app.processEvents()


def test_partial_saved_rose_uses_numeric_availability_and_scoped_catalogue(tmp_path):
    from overlay_acceptance_fixture import create
    from leak_risk_desktop.trial_service import TrialRuns,raw,sha
    from leak_risk_desktop.saved_risk_overlay_store import submit_overlay,load_overlay
    project=create(tmp_path/'case');runs=TrialRuns(project)
    rows=candidates(runs);task=rows[0].task
    path=runs.root/task
    request=json.loads((path/'request.json').read_bytes())
    source=request['inputs']['source_tasks'][0]
    parent=runs.request(source)['metadata']['linked_task_id']
    request['metadata'].update(wind_rose_contract='wind_rose_risk_v1',base_source_task=parent)
    request['content_sha256']=sha(raw({k:request[k] for k in ('kind','model','inputs','options','metadata')}))
    (path/'request.json').write_text(json.dumps(request),encoding='utf-8')
    (path/'binding.json').write_text(json.dumps({'request_sha256':sha((path/'request.json').read_bytes())}),encoding='utf-8')
    state=json.loads((path/'state.json').read_bytes());state['status']='partial'
    (path/'state.json').write_text(json.dumps(state),encoding='utf-8')
    runs=TrialRuns(project);read=runs.read;describe=runs.describe
    def risk_read(task):
        assert runs._header_model(runs.root/task/'request.json') in ('risk_v14','risk_overlay_v1')
        return read(task)
    runs.read=risk_read
    def named(task):
        assert task!=source, 'weather consequence arrays must not be loaded for a name'
        return describe(task)
    runs.describe=named
    selected=next(r for r in candidates(runs) if r.task==task)
    assert selected.wind_rose and not selected.ir_issue and not selected.social_issue
    assert selected.weather_count==1 and '风玫瑰风险' in selected.name
    new=submit_overlay(runs,[task]);loaded=load_overlay(TrialRuns(project),new)
    assert loaded['rows'][0].wind_rose and loaded['values']==selected.values
    assert len(candidates(runs))==2


def test_scoped_header_routing_is_conservative(tmp_path):
    from leak_risk_desktop.trial_service import TrialRuns
    path=tmp_path/'request.json'
    for text,expected in [
        ('{"kind":"m5","model":"risk_v14","inputs":{}}','risk_v14'),
        ('{"kind":"m3","model":"gaussian","inputs":{}}','gaussian'),
        ('{"inputs":{},"model":"risk_v14"}',None),
        ('{"metadata":{"model":"gaussian"},"model":"risk_v14"}',None),
        ('{"model":',None),
    ]:
        path.write_text(text,encoding='utf-8')
        assert TrialRuns._header_model(path)==expected
