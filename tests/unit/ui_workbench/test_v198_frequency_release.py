"""Real M1 -> saved M3 -> risk preparation path with release switches off."""
import time
import pytest
from PySide6.QtTest import QTest
from common import feature_flags
from test_risk_v14_editor import ctx, base_ctx, app, generate, sources
from test_fire_linked_controls import prepare_linked
from leak_risk_desktop.workspace import WorkspaceSession
from leak_risk_desktop.risk_workspace import load_editor
from modules.module5_risk.v14 import calculate_risk_v14


def test_release_frequency_preparation_saved_source_roundtrip(ctx, app):
    assert not feature_flags.EVENT_OVERLAY
    w,path,_=ctx
    task=prepare_linked(w.fire_page,w)
    w.fire_page.dirty=False
    w.navigate(5);p=w.risk_page;generate(p,app)
    for row in p._rows:
        row.update(selected=row['task']==task,frequency='1e-5',
                   weather_probability='1',wind_probability='1',
                   immediate_probability='.2',conditional_delayed_probability='0',exposure_s='600')
    p.fill_sources();p.save()
    # Actual asynchronous check, not a mock build_request or worker.
    p.check()
    deadline=time.monotonic()+20
    while p._prepare_jobs and time.monotonic()<deadline:QTest.qWait(20)
    assert not p._prepare_jobs
    assert p.progress.format()=='检查完成',p.note.text()
    q=p.make_request();result=calculate_risk_v14(q)
    assert q.base.scenarios[0].annual_frequency==pytest.approx(8e-6,rel=1e-14)
    assert result.status in ('partial','succeeded')
    p.save();saved=load_editor(w.session)
    assert 'result_display' not in saved
    session=WorkspaceSession();session.open(path)
    assert load_editor(session)==saved
    w.open_project(path);w.navigate(5);app.processEvents()
    reopened=w.risk_page.make_request()
    # Each NEW request has its own run identity. Compare every other input,
    # then evaluate an identical run identity for a strict result comparison.
    reopened=reopened.model_copy(update={'base':reopened.base.model_copy(update={
        'calculation_run_id':q.base.calculation_run_id})})
    assert reopened.model_dump()==q.model_dump()
    after=calculate_risk_v14(reopened).model_dump()
    before=result.model_dump()
    for value in (before,after):
        for key in ('started_at','finished_at'):value['result'].pop(key)
    assert after==before
    w.risk_page.dirty=False
