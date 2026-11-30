"""Region UI tests use temporary image and workspace, never production data."""
import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication, QMessageBox
from leak_risk_desktop.workspace import WorkspaceSession
from leak_risk_desktop.m1_aggregate import AggregateRegionManager
from leak_risk_desktop.m1_region import RegionInput, WellInput, M1UiError
from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow

@pytest.fixture
def app(): return QApplication.instance() or QApplication([])

def input_value(tmp_path):
    path=tmp_path/'map.png'; Image.new('RGB',(100,50),'navy').save(path)
    return RegionInput(region_name='测试区域',image_path=str(path),east_west_m=1000.,north_south_m=500.,north_up=True,coordinate_type='GCJ-02',control_pixel_u=50.,control_pixel_v=25.,control_longitude_deg=105.,control_latitude_deg=30.)

def manager(tmp_path):
    s=WorkspaceSession(); s.create('测试项目'); s.save(tmp_path/'workspace.json')
    m=AggregateRegionManager(s); m.quality_origin='development_synthetic'
    return m

def choose_unsaved_button(label):
    """Drive the real QMessageBox.exec() flow without a global auto-confirm."""
    def exec_dialog(box):
        matches=[button for button in box.buttons() if button.text()==label]
        assert len(matches)==1, f"未找到唯一的未保存确认按钮：{label}"
        matches[0].click()
        return 0
    return exec_dialog

def test_adapter_save_restart_wells_and_project_isolation(tmp_path,app):
    m=manager(tmp_path); value=input_value(tmp_path); original=(tmp_path/'map.png').read_bytes()
    a=m.create_region(value)
    w=m.add_well(a.project.ref,WellInput(well_name='井站二',x_m=20.,y_m=50.))
    m.update_well(w.ref,WellInput(well_name='井站二',x_m=30.,y_m=40.))
    assert len(m.list_wells(a.project.ref.record_id))==2
    s=WorkspaceSession(); s.open(tmp_path/'workspace.json'); m2=AggregateRegionManager(s)
    assert m2.get_region(a.project.ref)==m.get_region(a.project.ref)
    assert m2.get_region(a.project.ref).metadata.coordinate_type=='GCJ-02'
    m2.delete_well(w.ref); assert len(m2.list_wells(a.project.ref.record_id))==1
    assert (tmp_path/'map.png').read_bytes()==original
    s.create('其他项目'); s.save(tmp_path/'other.json')
    assert m2.list_regions()==()
    with pytest.raises(M1UiError): m2.get_region(a.project.ref)

def test_ui_new_save_cancel_reload_no_solver(tmp_path,app,monkeypatch):
    import sys
    calls=[]; previous=sys.getprofile()
    forbidden={'route_module3','route_module4','publish_m4_effect_field','run_steady_gaussian_vce_link','calculate_risk','calculate_risk_v13','run_dispersion'}
    def profile(frame,event,arg):
        if event=='call' and frame.f_code.co_name in forbidden: calls.append(frame.f_code.co_name)
    sys.setprofile(profile)
    window=M1AggregateMainWindow(); window.session.create('区域UI测试'); window.session.save(tmp_path/'ui.json'); window.reset_context(); window.navigate(1)
    page=window.m1_data
    try:
        value=input_value(tmp_path); page.new_region()
        page.region_name.setText(value.region_name); page.image_path.setText(value.image_path)
        page.east_west.setText('1000'); page.north_south.setText('500'); page.north_up.setChecked(True)
        page.pending_control=(50.,25.); page.longitude.setText('105'); page.latitude.setText('30'); page.origin.setCurrentIndex(2)
        page.save_region(); app.processEvents()
        assert page.region is not None and not page.region_dirty
        assert page.current_well_ref.record_id==page.region.metadata.control_well_id
        page.region_name.setText('未保存'); page._mark_region_dirty()
        monkeypatch.setattr(QMessageBox,'exec',choose_unsaved_button('取消'))
        page.new_region(); assert page.region_name.text()=='未保存'
        window.navigate(1); assert page.region_name.text()=='未保存'
        monkeypatch.setattr(QMessageBox,'exec',choose_unsaved_button('放弃修改'))
        page.new_region(); assert page.region is None and page.region_name.text()==''
        page.region_dirty=False; page.reload(); assert page.region_name.text()==value.region_name
        page.new_well(); page.pending_well=(15.,25.); page.well_name.setText('井站二'); page.save_well()
        assert page.well_list.count()==2
        # All five Module 1 pages are now real editors; population/targets stay
        # M1-only and do not invoke the risk calculation chain.
        assert page.tabs.widget(2) is page.gas_page
        assert page.tabs.widget(3) is page.weather_page
        assert page.tabs.widget(4) is page.population_page
        window.session.create('空项目'); window.session.save(tmp_path/'empty.json'); window.reset_context(); page.reload()
        assert page.region is None and page.well_list.count()==0 and page.region_map.metadata is None
    finally:
        page.region_dirty=False; page.well_dirty=False; window.confirm_unsaved=lambda:'discard'; window.close(); app.processEvents()
        sys.setprofile(previous)
    assert calls==[]

def test_ui_save_failure_keeps_input_and_no_false_saved(tmp_path,app,monkeypatch):
    window=M1AggregateMainWindow(); window.session.create('测试'); window.session.save(tmp_path/'ui.json'); window.reset_context()
    page=window.m1_data; value=input_value(tmp_path)
    page.new_region(); page.region_name.setText('保留输入'); page.image_path.setText(value.image_path)
    page.east_west.setText('1000'); page.north_south.setText('500'); page.north_up.setChecked(True); page.pending_control=(50.,25.)
    page.longitude.setText('105'); page.latitude.setText('30'); page.origin.setCurrentIndex(2)
    monkeypatch.setattr(page.manager,'create_region',lambda *a: (_ for _ in ()).throw(OSError('模拟资产写入失败')))
    try:
        page.save_region(); assert page.region is None and page.region_dirty and page.region_name.text()=='保留输入'
    finally: page.region_dirty=False; window.confirm_unsaved=lambda:'discard'; window.close(); app.processEvents()

def test_adapter_requires_explicit_origin_and_immutable_validated_version(tmp_path,app):
    m=manager(tmp_path); value=input_value(tmp_path); m.quality_origin=None
    with pytest.raises(M1UiError): m.create_region(value)
    m.quality_origin='development_synthetic'; a=m.create_region(value)
    m.validate_region(a.project.ref)
    with pytest.raises(M1UiError): m.update_region(a.project.ref,value)
    b=m.revise_region(a.project.ref)
    assert b.project.ref.version==2
    assert m.get_region(a.project.ref).metadata==a.metadata

def test_unsaved_workspace_no_partial_region_or_asset(tmp_path,app):
    m=manager(tmp_path); value=input_value(tmp_path)
    m.session.revise(name='unsaved')
    with pytest.raises(M1UiError): m.create_region(value)
    assert not (tmp_path/'workspace.m1.sqlite').exists()

def test_map_transform_preserves_original_pixel_coordinates(tmp_path,app):
    from PySide6.QtCore import QPointF
    from leak_risk_desktop.m1_map import EngineeringMapView
    m=manager(tmp_path); a=m.create_region(input_value(tmp_path))
    view=EngineeringMapView(); view.resize(800,600); view.set_map(a.map_path,a.metadata)
    # Transform and translation are display-only; use the same original image point.
    for scale in (1.0,2.0,5.0):
        view.resetTransform(); view.scale(scale,scale); view.translate(17,9)
        _,_,x,y=view.engineering_from_viewport(view.mapFromScene(QPointF(50,25)))
        assert abs(x-500.)<=10./scale and abs(y-250.)<=10./scale
    assert a.metadata.control_x_m==500. and a.metadata.control_y_m==250.

def test_ui_calls_only_aggregate_service_no_solver_imports():
    import ast
    from pathlib import Path
    import leak_risk_desktop.m1_aggregate as module
    tree=ast.parse(Path(module.__file__).read_text(encoding='utf8'))
    names=[n.func.attr for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)]
    assert not {'execute','route_module3','route_module4','publish_m4_effect_field','run_steady_gaussian_vce_link'} & set(names)
    assert 'save_station' in names and 'create' in names

def test_closed_window_releases_owned_advanced_dialog(app):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    window=M1AggregateMainWindow(); dialog=window.advanced_dialog
    window.confirm_unsaved=lambda:'discard'; window.close()
    QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    assert not isValid(dialog), 'closed M1 window must not leave a hidden global QDialog'
