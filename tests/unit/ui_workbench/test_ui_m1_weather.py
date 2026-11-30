"""Focused checks for the Module 1 weather and wind UI."""
from __future__ import annotations

from pathlib import Path
import csv
import sqlite3

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
from leak_risk_desktop.m1_region import RegionInput
from modules.module1_basic_data.weather_data import COMPASS_16, JointWindCondition


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def _window(tmp_path, app, *, name="气象UI测试"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    image = tmp_path / "map.png"; Image.new("RGB", (100, 50), "#244b66").save(image)
    window = M1AggregateMainWindow(); window.session.create(name); window.session.save(tmp_path / "workspace.json")
    window.reset_context(); window.navigate(1); page = window.m1_data
    page.new_region(); page.region_name.setText("北区"); page.image_path.setText(str(image))
    page.east_west.setText("1000"); page.north_south.setText("500"); page.north_up.setChecked(True)
    page.pending_control=(50.0,25.0); page.control_x.setText("500"); page.control_y.setText("250")
    page.longitude.setText("105"); page.latitude.setText("30"); page.origin.setCurrentIndex(page.origin.findData("development_synthetic"))
    assert page.save_region()=="saved"
    page.tabs.setCurrentIndex(3); weather=page.weather_page; weather.refresh_context(force=True); app.processEvents()
    return window,page,weather


def _close(window, app):
    page=window.m1_data; page.region_dirty=False; page.well_dirty=False
    page.gas_page._saved_signature=page.gas_page._signature(); page.weather_page._saved_signature=page.weather_page._signature()
    window.confirm_unsaved=lambda:"discard"; window.close(); app.processEvents()


def _representative(weather):
    weather.new_weather(); weather.name_edit.setText("冬季代表风况")
    weather.height_edit.setText("10"); weather.temperature_edit.setText("15"); weather.pressure_edit.setText("101.325")
    weather.direction_combo.setCurrentIndex(0); weather.speed_edit.setText("2.5")
    weather.stability_combo.setCurrentIndex(weather.stability_combo.findData("D"))
    weather.region_list.item(0).setSelected(True)


def _rose(weather):
    weather.new_weather(); weather.name_edit.setText("年度联合风况")
    weather.height_edit.setText("10"); weather.temperature_edit.setText("20"); weather.pressure_edit.setText("100")
    weather.mode_combo.setCurrentIndex(weather.mode_combo.findData("wind_rose")); weather.region_list.item(0).setSelected(True)
    weather.add_row(("N","0","0","2","1","D","50","否",""))
    weather.add_row(("S","180","2","4","3","E","50","否",""))


def count(path, table):
    with sqlite3.connect(path) as db: return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_representative_save_reopen_restart_and_stability(tmp_path, app):
    window,page,weather=_window(tmp_path,app); workspace=window.session.path
    try:
        _representative(weather); weather.calm_check.setChecked(True)
        assert "可能不适用于静风" in weather.calm_notice.text()
        assert weather.save()=="saved"; identity=(weather.current.weather_id,weather.current.version)
        assert weather.current.representative_wind.stability_class=="D"
        assert weather.current.ambient_temperature_c==15 and weather.current.ambient_absolute_pressure_kpa==101.325
    finally: _close(window,app)
    reopened=M1AggregateMainWindow()
    try:
        reopened.session.open(workspace); reopened.reset_context(); reopened.navigate(1); reopened.m1_data.tabs.setCurrentIndex(3)
        item=reopened.m1_data.weather_page.list_widget.item(0); assert item.text()=="冬季代表风况"
        reopened.m1_data.weather_page.list_widget.setCurrentRow(0)
        assert reopened.m1_data.weather_page.current.weather_id==identity[0]
    finally: _close(reopened,app)


def test_direction_and_dispersion_sync_all_16_sectors(tmp_path, app):
    window,_page,weather=_window(tmp_path,app)
    try:
        assert weather.direction_combo.count()==16
        for index,(code,angle,name) in enumerate(COMPASS_16):
            weather.direction_combo.setCurrentIndex(index)
            assert float(weather.angle_edit.text())==angle
            assert name in weather.direction_summary.text()
            assert f"{(angle+180)%360:g}°" in weather.direction_summary.text()
        weather.angle_edit.setText("91")
        assert weather.direction_combo.currentData()[0]=="E"
    finally: _close(window,app)


def test_wind_rose_table_add_copy_delete_frequency_and_chart(tmp_path, app):
    window,_page,weather=_window(tmp_path,app)
    try:
        _rose(weather); assert weather.table.rowCount()==2
        assert weather.frequency_label.text()=="共2组｜联合概率合计：1｜发生频率合计：100.0000%"
        assert "北风" in weather.table.item(0,0).text()
        weather.table.selectRow(0); weather.duplicate_rows(); assert weather.table.rowCount()==3
        weather.delete_rows(); assert weather.table.rowCount()==2
        image=weather.rose_chart.grab().toImage(); assert not image.isNull() and image.width()>100
    finally: _close(window,app)


def test_csv_import_and_precise_invalid_row_message(tmp_path, app):
    window,_page,weather=_window(tmp_path,app)
    try:
        path=tmp_path/"wind.csv"
        with path.open("w",encoding="utf-8-sig",newline="") as stream:
            writer=csv.writer(stream); writer.writerow(("来风方向或扇区","来风方向角（°）","风速下限（m/s）","风速上限（m/s）","代表风速（m/s）","大气稳定度","发生频率（%）","静风","备注"))
            writer.writerow(("NE","45","1","3","2","C","100","否","春季"))
        assert weather.import_file(path) and weather.table.rowCount()==1
        from leak_risk_desktop.wind_rose_risk import parse_wind_rose
        shared=parse_wind_rose(path)
        assert shared.records[0].wind_direction_deg==45
        assert shared.records[0].representative_speed_m_s==2
        assert shared.probability_total==1
        bad=tmp_path/"bad.csv"
        with bad.open("w",encoding="utf-8-sig",newline="") as stream:
            writer=csv.writer(stream); writer.writerow(("来风方向或扇区","来风方向角（°）","风速下限（m/s）","风速上限（m/s）","代表风速（m/s）","大气稳定度","发生频率（%）","静风","备注"))
            writer.writerow(("NE","45","1","3","不是数值","C","100","否",""))
        with pytest.raises(Exception,match="第2行的代表风速不是有效数字"): weather.import_file(bad)
        assert weather.table.rowCount()==1, "failed import must preserve original rows"
    finally: _close(window,app)


def test_frequency_and_row_validation_fail_closed(tmp_path, app):
    window,_page,weather=_window(tmp_path,app)
    try:
        _rose(weather); weather.table.item(1,7).setText("40")
        assert weather.save()=="failed"
        weather.table.item(1,7).setText("50"); weather.table.item(1,5).setText("9")
        assert weather.save()=="failed"
        weather.table.item(1,5).setText("3"); weather.table.item(1,6).setText("G")
        assert weather.save()=="failed"
    finally: _close(window,app)


def test_calm_row_may_omit_direction_but_is_explicit(tmp_path, app):
    row=JointWindCondition(direction_label=None,direction_deg=None,speed_lower_m_s=0,speed_upper_m_s=0.5,
        representative_speed_m_s=0.2,stability_class="F",frequency_percent=100,calm=True)
    assert row.display_name.startswith("静风｜")


def test_wind_rose_save_and_no_change_does_not_duplicate(tmp_path, app):
    window,_page,weather=_window(tmp_path,app)
    try:
        _rose(weather); assert weather.save()=="saved"
        database=Path(window.session.document.m1_database); assert count(database,"m1_weather_records")==1
        assert weather.save()=="no_change"; assert count(database,"m1_weather_records")==1
        assert weather.current.mode=="wind_rose" and len(weather.current.wind_rose_rows)==2
    finally: _close(window,app)


def test_multi_region_binding_and_project_isolation(tmp_path, app):
    window,page,weather=_window(tmp_path/"a",app,name="项目A")
    try:
        second=tmp_path/"a"/"second.png"; Image.new("RGB",(60,40),"green").save(second)
        page.manager.quality_origin="development_synthetic"
        page.manager.create_region(RegionInput(region_name="南区",image_path=str(second),east_west_m=600,north_south_m=400,north_up=True,
            coordinate_type="CGCS2000",control_pixel_u=30,control_pixel_v=20,control_longitude_deg=105.1,control_latitude_deg=29.9))
        weather.refresh_context(force=True); assert weather.region_list.count()==2
        _representative(weather)
        for index in range(weather.region_list.count()): weather.region_list.item(index).setSelected(True)
        assert weather.save()=="saved" and len(weather.current.regions)==2
        other,_other_page,other_weather=_window(tmp_path/"b",app,name="项目B")
        try: assert other_weather.list_widget.count()==0
        finally: _close(other,app)
    finally: _close(window,app)


def test_required_environment_fields_and_region_are_enforced(tmp_path, app):
    window,_page,weather=_window(tmp_path,app)
    try:
        _representative(weather); weather.height_edit.setText("-1"); assert weather.save()=="failed"
        weather.height_edit.setText("10"); weather.pressure_edit.setText("abc"); assert weather.save()=="failed"
        weather.pressure_edit.setText("100"); weather.region_list.clearSelection(); assert weather.save()=="failed"
    finally: _close(window,app)


def test_ui_workflow_never_calls_solver(tmp_path, app):
    import sys
    calls=[]; previous=sys.getprofile(); forbidden={"route_module3","route_module4","run_dispersion","calculate_risk"}
    def profile(frame,event,arg):
        if event=="call" and frame.f_code.co_name in forbidden: calls.append(frame.f_code.co_name)
    sys.setprofile(profile)
    window,_page,weather=_window(tmp_path,app)
    try: _representative(weather); assert weather.save()=="saved"
    finally: _close(window,app); sys.setprofile(previous)
    assert calls==[]
