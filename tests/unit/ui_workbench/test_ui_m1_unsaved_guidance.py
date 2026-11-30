"""Focused checks for Module 1 unsaved-change identity and navigation."""
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
from leak_risk_desktop.trial_window import TrialMainWindow


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def build_window(tmp_path: Path, app):
    tmp_path.mkdir(parents=True,exist_ok=True)
    image=tmp_path/"map.png"; Image.new("RGB",(100,50),"#31546b").save(image)
    window=M1AggregateMainWindow(); window.session.create("未保存状态测试")
    window.session.save(tmp_path/"workspace.json"); window.reset_context(); window.navigate(1)
    page=window.m1_data; page.new_region(); page.region_name.setText("北区"); page.image_path.setText(str(image))
    page.east_west.setText("1000"); page.north_south.setText("500"); page.north_up.setChecked(True)
    page.pending_control=(50.0,25.0); page.control_x.setText("500"); page.control_y.setText("250")
    page.longitude.setText("105"); page.latitude.setText("30")
    page.origin.setCurrentIndex(page.origin.findData("development_synthetic")); assert page.save_region()=="saved"
    app.processEvents(); return window,page


def close_window(window,page,app):
    page._choose_unsaved_action=lambda _changes:"discard"
    window.confirm_unsaved=lambda:"discard"; window.close(); app.processEvents()


def test_loaded_saved_data_switches_without_false_warning(tmp_path,app):
    window,page=build_window(tmp_path,app)
    try:
        assert page.unsaved_changes()==[]
        window.navigate(2)
        assert window.current_page==2
        assert "无未保存修改" in window.save_badge.text()
    finally: close_window(window,page,app)


def test_precise_field_and_revert_to_saved_value(tmp_path,app):
    window,page=build_window(tmp_path,app)
    try:
        page.north_south.setText("600")
        change=page.unsaved_changes()[0]
        assert (change["section"],change["subject"],change["fields"])==(
            "区域与地图","北区",["南北宽度"])
        assert "未保存：区域与地图" in window.save_badge.text()
        page.north_south.setText("500.0")
        assert page.unsaved_changes()==[]
    finally: close_window(window,page,app)


def test_station_uses_content_difference_not_change_event(tmp_path,app):
    window,page=build_window(tmp_path,app)
    try:
        page.tabs.setCurrentIndex(1); page.select_well(0)
        original=page.well_name.text(); page.well_name.setText(original+"临时")
        page._mark_well_dirty(); assert page.unsaved_changes()[0]["fields"]==["井站名称"]
        page.well_name.setText(original); page._mark_well_dirty()
        assert page.unsaved_changes()==[]
    finally: close_window(window,page,app)


def test_multiple_columns_are_listed(tmp_path,app):
    window,page=build_window(tmp_path,app)
    try:
        page.north_south.setText("550")
        gas=page.gas_page; page.tabs.setCurrentIndex(2); gas.refresh_context(force=True)
        gas.name_edit.setText("新气样")
        sections=[item["section"] for item in page.unsaved_changes()]
        assert sections==["区域与地图","天然气组成"]
        assert page.UNSAVED_ACTION_LABELS==('保存并继续','放弃修改','取消')
    finally: close_window(window,page,app)


@pytest.mark.parametrize("action,expected_page,expected_value",[
    ("cancel",1,"600"),
    ("discard",2,"500.0"),
    ("save",2,"600.0"),
])
def test_navigation_actions_preserve_identity(tmp_path,app,action,expected_page,expected_value):
    window,page=build_window(tmp_path/action,app)
    try:
        page.north_south.setText("600"); page._choose_unsaved_action=lambda _changes:action
        window.navigate(2)
        assert window.current_page==expected_page
        if action=="discard":
            window.navigate(1)
        assert float(page.north_south.text())==float(expected_value)
        assert (not page.unsaved_changes()) if action!="cancel" else bool(page.unsaved_changes())
    finally: close_window(window,page,app)


def test_save_failure_keeps_input_and_navigation(tmp_path,app):
    window,page=build_window(tmp_path,app)
    try:
        page.north_south.setText("错误数值"); page._choose_unsaved_action=lambda _changes:"save"
        window.navigate(2)
        assert window.current_page==1
        assert page.north_south.text()=="错误数值"
        assert page.unsaved_changes()[0]["section"]=="区域与地图"
    finally: close_window(window,page,app)


def test_trial_navigation_cancel_restores_visible_selection(tmp_path,app):
    window=TrialMainWindow(); window.session.create("内测导航测试"); window.session.save(tmp_path/"trial.json")
    window.reset_context(); window.navigate(1); page=window.m1_data; page.new_region()
    try:
        page._choose_unsaved_action=lambda _changes:"cancel"
        window.navigate(2)
        assert window.current_page==1 and window.stack.currentIndex()==1
        assert window.nav[1].isChecked() and not window.nav[2].isChecked()
    finally:
        page._choose_unsaved_action=lambda _changes:"discard"
        window.confirm_unsaved=lambda:"discard"; window.close(); app.processEvents()
