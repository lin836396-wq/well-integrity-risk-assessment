"""Real small M3/M5 calculations through the single-source UI and saved overlay."""
import time
from copy import deepcopy
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from test_fire_linked_controls import app,ctx,prepare_linked
from test_risk_v14_editor import generate
from modules.module5_risk.scenario_frequency import TOXIC_POLICY


def prepare_case(window,app):
    """Reusable tiny case for automated and native desktop acceptance, no originals."""
    first=prepare_linked(window.fire_page,window)
    runs=window.trial_runs();original=runs.request(first)
    inputs=deepcopy(original['inputs']);inputs['scenario_id']='single-source-independent-2'
    second=runs.submit('m3',original['model'],inputs,metadata={**original['metadata'],'name':'独立泄漏二（小型验收）'})
    runs.execute(second)
    assert runs.read(second)[1]['status']=='succeeded'
    window.navigate(5);page=window.risk_page;generate(page,app)
    page.grid_fields['ymax'].setText('20');page.grid_fields['dy'].setText('10');page.generate()
    for row in page._rows:
        row.update(selected=False,frequency='1e-5' if row['task']==first else '2e-5',
            weather_probability='1',wind_probability='1',immediate_probability='.2',
            conditional_delayed_probability='.3',exposure_s='600',frequency_policy=TOXIC_POLICY)
    from leak_risk_desktop.m1_population import PopulationTargetManager
    from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
    PopulationTargetManager(window.session).save_population(region_id=page.context.region_id,
        region_version=page.context.version,name='小型验收8人',maximum_people=8,
        geometry=LocalGeometry(shape='rectangle',points=tuple(LocalPoint(x_m=x,y_m=y)
            for x,y in [(0,0),(100,0),(100,20),(0,20)])))
    page.context=page.reader.load(page.region.currentData());page.refresh_population_objects()
    page.population_objects.setCurrentIndex(0);page.area_population();page.inventory.setChecked(True)
    page.fill_sources();page.save();page.tabs.setCurrentIndex(0)
    return first,second


def settle(app,predicate,seconds=45):
    deadline=time.monotonic()+seconds
    while not predicate() and time.monotonic()<deadline:
        app.processEvents();time.sleep(.01)
    app.processEvents();assert predicate(),'calculation did not finish'


def test_calculate_two_single_sources_then_overlay_and_weather_batch(ctx,app):
    from leak_risk_desktop.saved_risk_overlay import candidates
    from leak_risk_desktop.wind_rose_risk import WindRoseImport,WindRoseRecord
    from leak_risk_desktop.wind_rose_risk_dialog import WindRoseRiskDialog
    window,_,_=ctx;first,second=prepare_case(window,app);page=window.risk_page;runs=window.trial_runs()
    tasks=[];originals={t:(runs.root/t/'request.json').read_bytes() for t in (first,second)}
    try:
        for source in (first,second):
            i=next(i for i,r in enumerate(page._rows) if r['task']==source)
            QTest.mouseClick(page.sources.cellWidget(i,0),Qt.MouseButton.LeftButton)
            assert [r['task'] for r in page.selected_rows()]==[source]
            QTest.mouseClick(page.run_button,Qt.MouseButton.LeftButton)
            settle(app,lambda:page._prepare is None and page._task is None and not any(w.isRunning() for w in window.trial_workers))
            rows=candidates(runs)
            tasks=[r.task for r in rows]
            assert len(tasks)==(1 if source==first else 2)
        rows=candidates(runs)
        assert all(len(r.leaves)==1 and not r.ir_issue and not r.social_issue for r in rows)
        assert all(len(runs.request(t)['inputs']['base']['scenarios'])==1 for t in tasks)
        expected={p:sum(r.values[p] for r in rows) for p in rows[0].values}
        page.open_saved_risk_overlay();panel=page.saved_overlay
        settle(app,lambda:panel.worker is None)
        assert panel.table.rowCount()==2
        QTest.mouseClick(panel.buttons['全选'],Qt.MouseButton.LeftButton)
        QTest.mouseClick(panel.buttons['叠加计算'],Qt.MouseButton.LeftButton)
        settle(app,lambda:panel.worker is None)
        assert panel.output['values']==pytest.approx(expected)
        fatalities=[f for r in rows for f in r.fatalities]
        assert all(p.exceedance_frequency_a_inv==pytest.approx(sum(f.annual_frequency for f in fatalities
            if f.fn_integer_fatalities>=p.n_threshold)) for p in panel.output['fn'])
        panel.show_results();app.processEvents()
        view=window.results_framework.risk_results_page.saved_overlay
        assert view.output['values']==pytest.approx(expected) and view.figure.axes[0].lines
        window.navigate(5);page.tabs.setCurrentIndex(0)
        dialog=WindRoseRiskDialog(page)
        dialog.source.setCurrentIndex(dialog.source.findData(first))
        dialog.document=WindRoseImport(source_name='two-small-weather-records',source_sha256='a'*64,records=(
            WindRoseRecord(wind_direction_deg=270,representative_speed_m_s=3,joint_probability=.4,source_id='small:1'),
            WindRoseRecord(wind_direction_deg=270,representative_speed_m_s=4,joint_probability=.6,source_id='small:2')))
        dialog.show_document();dialog.show()
        QTest.mouseClick(dialog.start,Qt.MouseButton.LeftButton)
        settle(app,lambda:dialog.worker is None)
        assert '已完成2条气象记录' in dialog.status.text(),dialog.status.text()
        weather_task=window.results_framework.risk_results_page.records.currentData()
        request=runs.request(weather_task)
        assert len(request['inputs']['base']['scenarios'])==2
        annual=[s['annual_frequency'] for s in request['inputs']['base']['scenarios']]
        assert annual==pytest.approx([2.24e-6,3.36e-6])
        assert all((runs.root/t/'request.json').read_bytes()==originals[t] for t in originals)
        dialog.close();dialog.deleteLater()
    finally:
        page.shutdown_preparation();page.saved_overlay.shutdown();page.dirty=False
