"""Focused tests for Module 1 population areas and sensitive targets."""
from pathlib import Path
import sqlite3

import pytest
from PIL import Image
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QMessageBox

from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
from modules.module1_basic_data.population_targets import LocalGeometry, LocalPoint, M5_TARGET_CATEGORIES


@pytest.fixture(scope="session")
def app(): return QApplication.instance() or QApplication([])


def _window(tmp_path, app, name="人口UI测试"):
    tmp_path.mkdir(parents=True,exist_ok=True); image=tmp_path/"map.png"; Image.new("RGB",(100,50),"#244b66").save(image)
    window=M1AggregateMainWindow(); window.session.create(name); window.session.save(tmp_path/"workspace.json"); window.reset_context(); window.navigate(1); page=window.m1_data
    page.new_region(); page.region_name.setText("评价区域"); page.image_path.setText(str(image)); page.east_west.setText("1000"); page.north_south.setText("500"); page.north_up.setChecked(True); page.pending_control=(50.,25.); page.control_x.setText("500"); page.control_y.setText("250"); page.longitude.setText("105"); page.latitude.setText("30"); page.origin.setCurrentIndex(page.origin.findData("development_synthetic")); assert page.save_region()=="saved"
    page.tabs.setCurrentIndex(4); data=page.population_page; data.refresh_context(force=True); app.processEvents(); return window,page,data


def _close(window,app):
    page=window.m1_data; page.region_dirty=False; page.well_dirty=False
    page.gas_page._saved_signature=page.gas_page._signature(); page.weather_page._saved_signature=page.weather_page._signature()
    page.population_page._population_saved=page.population_page._population_signature(); page.population_page._target_saved=page.population_page._target_signature()
    window.confirm_unsaved=lambda:"discard"; window.close(); app.processEvents()


def _polygon(x0=100,y0=100,size=100):
    return LocalGeometry(shape="polygon",points=(LocalPoint(x_m=x0,y_m=y0),LocalPoint(x_m=x0+size,y_m=y0),LocalPoint(x_m=x0+size,y_m=y0+size),LocalPoint(x_m=x0,y_m=y0+size)))


def _population(data,geometry=None,name="生活区",maximum="100"):
    data._new_population("polygon"); data._population_drawn(geometry or _polygon()); data.population_name.setText(name); data.maximum_people.setText(maximum); count=int(maximum) if maximum.isdigit() else 0; data.daytime_people.setText(str(min(80,count))); data.nighttime_people.setText(str(min(60,count)))


def _target(data,geometry=None,name="学校"):
    data._new_target("point"); data._target_drawn(geometry or LocalGeometry(shape="point",points=(LocalPoint(x_m=350,y_m=220),))); data.target_name.setText(name); data.target_category.setCurrentIndex(data.target_category.findData("高度敏感防护目标")); data.target_height.setText("1.5"); data.target_capacity.setText("300"); data.target_inclusion.setCurrentIndex(data.target_inclusion.findData("uncertain_confirm_later"))


def test_polygon_rectangle_circle_area_density_and_unknown_notice(tmp_path,app):
    window,_page,data=_window(tmp_path,app)
    try:
        _population(data); assert data.population_geometry.area_m2==10000; assert data.population_area.text()=="10000.00 m²"; assert data.maximum_density.text()=="0.01 人/m²"; assert data.save_population()=="saved"
        rectangle=LocalGeometry(shape="rectangle",points=(LocalPoint(x_m=300,y_m=50),LocalPoint(x_m=500,y_m=50),LocalPoint(x_m=500,y_m=150),LocalPoint(x_m=300,y_m=150)))
        _population(data,rectangle,"矩形区","40"); assert rectangle.area_m2==20000 and data.save_population()=="saved"
        circle=LocalGeometry(shape="circle",points=(LocalPoint(x_m=700,y_m=250),),radius_m=50); _population(data,circle,"圆形区","20"); assert circle.area_m2>7800 and data.save_population()=="saved"
        assert "不代表人口为0" in data.tabs.widget(0).findChildren(type(data.no_map))[-2].text() or any("不代表人口为0" in label.text() for label in data.tabs.widget(0).findChildren(type(data.no_map)))
    finally: _close(window,app)


def test_population_validation_overlap_warning_and_invalid_people(tmp_path,app):
    window,_page,data=_window(tmp_path,app)
    try:
        _population(data); assert data.save_population()=="saved"
        _population(data,_polygon(150,150),"重叠区","50"); assert data.save_population()=="saved"; assert "重复统计" in data.population_warning.text()
        _population(data,_polygon(500,100),"错误人数","10"); data.daytime_people.setText("11"); assert data.save_population()=="failed"
        data.maximum_people.setText("1.5"); assert data.save_population()=="failed"
        with pytest.raises(ValueError): LocalGeometry(shape="polygon",points=(LocalPoint(x_m=0,y_m=0),LocalPoint(x_m=1,y_m=1)))
    finally: _close(window,app)


def test_point_and_area_targets_height_inclusion_and_categories(tmp_path,app):
    from typing import get_args
    from modules.module5_risk.phase2_contracts import Category
    window,_page,data=_window(tmp_path,app)
    try:
        assert M5_TARGET_CATEGORIES==get_args(Category)
        assert tuple(data.target_category.itemData(i) for i in range(data.target_category.count()-1))==M5_TARGET_CATEGORIES
        _target(data); assert data.save_target()=="saved"; point=data.current_target; assert point.evaluation_height_m==1.5 and point.population_inclusion=="uncertain_confirm_later"
        area=_polygon(600,100,80); _target(data,area,"医院"); data.target_inclusion.setCurrentIndex(data.target_inclusion.findData("included_no_repeat")); assert data.save_target()=="saved"; assert data.current_target.geometry.area_m2==6400
        data._new_target("point"); data._target_drawn(LocalGeometry(shape="point",points=(LocalPoint(x_m=50,y_m=50),))); data.target_name.setText("其他目标"); data.target_category.setCurrentIndex(data.target_category.findData("其他")); assert data.save_target()=="failed"; data.other_category.setText("应急集合点"); assert data.save_target()=="saved"
    finally: _close(window,app)


def test_save_reopen_restart_edit_delete_and_no_duplicate(tmp_path,app,monkeypatch):
    window,_page,data=_window(tmp_path,app); workspace=window.session.path
    try:
        _population(data); assert data.save_population()=="saved"; identity=data.current_population.population_id; assert data.current_population.created_at_utc and data.current_population.modified_at_utc; assert data.save_population()=="no_change"
        _target(data); assert data.save_target()=="saved"; target_id=data.current_target.target_id
    finally: _close(window,app)
    reopened=M1AggregateMainWindow()
    try:
        reopened.session.open(workspace); reopened.reset_context(); reopened.navigate(1); page=reopened.m1_data; page.tabs.setCurrentIndex(4); data=page.population_page; data.refresh_context(force=True)
        assert data.population_list.count()==1 and data.target_list.count()==1
        data.population_list.setCurrentRow(0); data.population_name.setText("生活区修改"); assert data.save_population()=="saved"; assert data.current_population.population_id==identity
        monkeypatch.setattr(QMessageBox,"question",lambda *a,**k: QMessageBox.StandardButton.Yes); data.target_list.setCurrentRow(0); data._delete_target(); assert data.target_list.count()==0
        with sqlite3.connect(reopened.session.document.m1_database) as db:
            assert db.execute("SELECT COUNT(*) FROM m1_population_areas").fetchone()[0]==1
            assert db.execute("SELECT COUNT(*) FROM m1_sensitive_targets WHERE id=?",(target_id,)).fetchone()[0]==0
    finally: _close(reopened,app)


def test_project_and_region_isolation(tmp_path,app):
    first,_page,data=_window(tmp_path/"a",app,"项目A")
    try:
        _population(data); assert data.save_population()=="saved"
        second,_p2,other=_window(tmp_path/"b",app,"项目B")
        try: assert other.population_list.count()==0 and other.target_list.count()==0
        finally: _close(second,app)
    finally: _close(first,app)


def test_map_transform_does_not_change_saved_engineering_geometry(tmp_path,app):
    window,_page,data=_window(tmp_path,app)
    try:
        geometry=_polygon(); _population(data,geometry); assert data.save_population()=="saved"
        before=data.current_population.geometry
        for scale in (0.8,2.0,4.0):
            data.population_map.resetTransform(); data.population_map.scale(scale,scale); data.population_map.translate(13,7)
            point=data.population_map.mapFromScene(QPointF(10,40)); _u,_v,x,y=data.population_map.engineering_from_viewport(point)
            assert 0<=x<=1000 and 0<=y<=500
        assert data.current_population.geometry==before
    finally: _close(window,app)


def test_used_records_immutable_and_no_solver_calls(tmp_path,app):
    import sys
    calls=[]; previous=sys.getprofile(); forbidden={"route_module3","route_module4","calculate_risk","calculate_risk_v13","run_dispersion"}
    def profile(frame,event,arg):
        if event=="call" and frame.f_code.co_name in forbidden: calls.append(frame.f_code.co_name)
    sys.setprofile(profile); window,_page,data=_window(tmp_path,app)
    try:
        _population(data); assert data.save_population()=="saved"
        database=Path(window.session.document.m1_database)
        from modules.module1_basic_data.population_targets import PopulationTargetRepository,PopulationTargetService
        repository=PopulationTargetRepository(database)
        try: PopulationTargetService(repository,owner_workspace_id=window.session.document.workspace_id).mark_population_used(data.current_population.population_id,data.current_population.version)
        finally: repository.close()
        region_id,region_version=data._region_identity(); data.current_population=data.manager.list_population(region_id,region_version)[0]; data.population_name.setText("另存名称"); data._confirm_used=lambda:True; assert data.save_population()=="saved"; assert data.current_population.version==2
    finally: _close(window,app); sys.setprofile(previous)
    assert calls==[]
