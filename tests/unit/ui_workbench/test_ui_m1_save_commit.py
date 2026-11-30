"""V80 UI retry identities survive lost replies; original UI labels unchanged."""
from pathlib import Path
import sys
import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication
from leak_risk_desktop.workspace import WorkspaceSession
from leak_risk_desktop.m1_aggregate import AggregateRegionManager
from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
from leak_risk_desktop.m1_region import RegionInput, M1UiError
from modules.module1_basic_data.region_service import RegionAggregateService


@pytest.fixture
def app(): return QApplication.instance() or QApplication([])


def setup(tmp_path):
    path=tmp_path/'source.png'; Image.new('RGB',(100,50),'navy').save(path)
    session=WorkspaceSession(); session.create('区域测试'); session.save(tmp_path/'work.json')
    manager=AggregateRegionManager(session); manager.quality_origin='development_synthetic'
    value=RegionInput(region_name='区域一',image_path=str(path),east_west_m=1000.,north_south_m=500.,
        north_up=True,coordinate_type='CGCS2000',control_pixel_u=50.,control_pixel_v=25.,control_longitude_deg=105.,control_latitude_deg=30.)
    return session,manager,value


def restart(session):
    other=WorkspaceSession(); other.open(session.path)
    manager=AggregateRegionManager(other); manager.quality_origin='development_synthetic'
    return manager


def test_ui_lost_reply_restart_retries_original_region(tmp_path,app,monkeypatch):
    session,manager,value=setup(tmp_path)
    real=manager._data
    monkeypatch.setattr(manager,'_data',lambda *a: (_ for _ in ()).throw(OSError('lost UI response')))
    with pytest.raises(OSError): manager.create_region(value)
    recovered=restart(session); original=recovered.create_region(value)
    assert len(recovered.list_regions())==1
    assert recovered.create_region(value)==original
    monkeypatch.setattr(manager,'_data',real)
    assert manager.create_region(value)==original


def test_ui_new_form_distinguishes_intent_from_repeated_click(tmp_path,app):
    session,manager,value=setup(tmp_path)
    manager.begin_region(); first=manager.create_region(value)
    assert manager.create_region(value)==first
    manager.begin_region(); second=manager.create_region(value)
    assert first.project.ref!=second.project.ref and len(manager.list_regions())==2
    assert restart(session).create_region(value)==second


def test_ui_same_data_other_project_not_reused(tmp_path,app):
    session,manager,value=setup(tmp_path); a=manager.create_region(value)
    session.create('其他项目'); session.save(tmp_path/'other.json')
    b=manager.create_region(value)
    assert a.project.ref!=b.project.ref
    with pytest.raises(M1UiError): manager.get_region(a.project.ref)


def test_request_journal_failure_prevents_service_submission(tmp_path,app,monkeypatch):
    _,manager,value=setup(tmp_path); calls=[]
    monkeypatch.setattr(RegionAggregateService,'prepare_save_request',lambda *a,**kw: (_ for _ in ()).throw(OSError('request write fault')))
    monkeypatch.setattr(RegionAggregateService,'create',lambda *a,**kw: calls.append(1))
    with pytest.raises(OSError): manager.create_region(value)
    assert calls==[] and manager.list_regions()==()


def test_ui_success_message_cleanup_failure_no_solver(tmp_path,app,monkeypatch):
    session,_,value=setup(tmp_path); window=M1AggregateMainWindow()
    window.session.open(session.path); window.reset_context(); page=window.m1_data
    calls=[]; old_profile=sys.getprofile()
    forbidden={'route_module3','route_module4','publish_m4_effect_field','run_steady_gaussian_vce_link','calculate_risk','calculate_risk_v13'}
    def profile(frame,event,arg):
        if event=='call' and frame.f_code.co_name in forbidden: calls.append(frame.f_code.co_name)
    sys.setprofile(profile)
    unlink=Path.unlink
    def fail(path,*a,**kw):
        if path.suffix=='.pending': raise PermissionError('persistent cleanup failure')
        return unlink(path,*a,**kw)
    monkeypatch.setattr(Path,'unlink',fail)
    try:
        page.new_region(); page.region_name.setText(value.region_name); page.image_path.setText(value.image_path)
        page.east_west.setText('1000'); page.north_south.setText('500'); page.north_up.setChecked(True)
        page.pending_control=(50.,25.); page.longitude.setText('105'); page.latitude.setText('30'); page.origin.setCurrentIndex(2)
        page.save_region()
        assert page.region is not None and not page.region_dirty
        assert window.session.messages[-1].text=='区域资料已保存。'
        original=page.region.project.ref
        page.save_region() # an immediate second click cannot create a second region
        assert len(page.manager.list_regions())==1 and page.region.project.ref==original
        assert restart(window.session).get_region(original).project.ref==original
    finally:
        sys.setprofile(old_profile)
        page.region_dirty=False; page.well_dirty=False; window.confirm_unsaved=lambda:'discard'; window.close(); app.processEvents()
    assert calls==[]


def test_cancel_new_form_retains_pending_request(tmp_path,app,monkeypatch):
    session,_,value=setup(tmp_path); window=M1AggregateMainWindow()
    window.session.open(session.path); window.reset_context(); page=window.m1_data
    page.manager.quality_origin='development_synthetic'
    first=page.manager.create_region(value)
    page.region_name.setText('未保存'); page.region_dirty=True
    monkeypatch.setattr(page,'_guard_dirty',lambda:False)
    try:
        page.new_region()
        assert page.region_name.text()=='未保存'
        assert page.manager.create_region(value)==first
        assert len(page.manager.list_regions())==1
    finally:
        page.region_dirty=False; window.confirm_unsaved=lambda:'discard'; window.close(); app.processEvents()


def test_confirmed_corrupt_save_cannot_be_abandoned_for_new_request(tmp_path,app):
    _,manager,value=setup(tmp_path); a=manager.create_region(value)
    a.map_path.write_bytes(b'corrupted')
    manager.begin_region()
    with pytest.raises(M1UiError): manager.create_region(value)
    # The corruption remains inspectable; no second region is created.
    with manager._aggregate_service() as service:
        assert len(service.list_regions())==1


def test_update_lost_reply_restart_does_not_write_second_asset(tmp_path,app,monkeypatch):
    session,manager,value=setup(tmp_path); a=manager.create_region(value)
    changed=value.model_copy(update={'region_name':'更新区域'})
    monkeypatch.setattr(manager,'_data',lambda *a: (_ for _ in ()).throw(OSError('lost update reply')))
    with pytest.raises(OSError): manager.update_region(a.project.ref,changed)
    other=restart(session); recovered=other.update_region(a.project.ref,changed)
    assert recovered.project.payload()['project_name']=='更新区域'
    with other._aggregate_service() as s:
        assert s.repository.db.execute('SELECT count(*) FROM assets').fetchone()[0]==2
    assert other.update_region(a.project.ref,changed)==recovered
