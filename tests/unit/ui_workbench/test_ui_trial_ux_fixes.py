"""Focused regression checks for internal-test UX fixes."""
import importlib.util
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from leak_risk_desktop.trial_window import ResultImagePane

HERE=Path(__file__).parent

def helper(path,name):
    spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

population=helper(HERE/'test_ui_m1_population_targets.py','ux_population_helpers')

@pytest.fixture(scope='session')
def app(): return QApplication.instance() or QApplication([])

def click_scene(view,x,y,app):
    point=view.mapFromScene(QPointF(x,y));QTest.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,pos=point);app.processEvents()

def move_scene(view,x,y,app):
    point=view.mapFromScene(QPointF(x,y));event=QMouseEvent(QEvent.Type.MouseMove,QPointF(point),QPointF(point),Qt.MouseButton.NoButton,Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier);view.mouseMoveEvent(event);app.processEvents()

def test_region_delete_action_explains_saved_protection_and_clears_unsaved(tmp_path,app,monkeypatch):
    window,page,_data=population._window(tmp_path,app)
    try:
        assert page.delete_region_button.isEnabled()
        notices=[]; monkeypatch.setattr(QMessageBox,'information',lambda *a,**k:notices.append(a[2]))
        assert page.delete_region()=='protected'; assert '已保存' in notices[0] and '不能直接删除' in notices[0]
        assert page.region_list.count()==1
        page.new_region();page.region_name.setText('临时待删除区域')
        monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.StandardButton.Yes)
        assert page.delete_region()=='deleted'; assert not page.region_name.text(); assert page.region_list.count()==1
    finally: population._close(window,app)

def test_polygon_rectangle_circle_have_live_preview_finish_and_cancel(tmp_path,app):
    window,_page,data=population._window(tmp_path,app)
    try:
        window.show();app.processEvents()
        view=data.population_map
        data._new_population('polygon'); assert data.population_finish.isVisibleTo(data)
        click_scene(view,10,40,app); assert len(view._drawing_items)>=1
        move_scene(view,30,30,app); assert len(view._drawing_items)>=2
        click_scene(view,30,30,app);click_scene(view,50,40,app);data._finish_population_draw()
        assert data.population_geometry.shape=='polygon' and len(data.population_geometry.points)==3 and not view._drawing_items

        data.cancel_population()
        data._new_population('rectangle');click_scene(view,10,40,app);move_scene(view,50,20,app)
        assert any(item.__class__.__name__=='QGraphicsPolygonItem' for item in view._drawing_items)
        click_scene(view,50,20,app);assert data.population_geometry.shape=='rectangle'

        data.cancel_population()
        data._new_population('circle');click_scene(view,25,25,app);move_scene(view,45,25,app)
        assert any(item.__class__.__name__=='QGraphicsEllipseItem' for item in view._drawing_items)
        data._cancel_population_draw();assert not view.drawing and not view._drawing_items

        data.cancel_population()
        target=data.target_map;data.tabs.setCurrentIndex(1);data._new_target('polygon')
        click_scene(target,10,40,app);move_scene(target,25,25,app);click_scene(target,25,25,app);click_scene(target,40,40,app);data._finish_target_draw()
        assert data.target_geometry.shape=='polygon' and len(data.target_geometry.points)==3
    finally: population._close(window,app)

def test_polygon_requires_three_vertices(tmp_path,app):
    window,_page,data=population._window(tmp_path,app)
    try:
        data._new_population('polygon');click_scene(data.population_map,10,40,app);click_scene(data.population_map,30,30,app)
        with pytest.raises(ValueError,match='至少需要三个'):data.population_map.finish_draw()
        assert data.population_map.drawing and len(data.population_map._drawing_items)>=2
    finally: population._close(window,app)

def test_result_image_always_rescales_from_original(app):
    pane=ResultImagePane();pane.resize(700,500);pane.show();app.processEvents()
    source=QPixmap(1240,886);source.fill(QColor('#123456'));pane.set_source(source);app.processEvents()
    assert pane.source.size()==source.size(); assert pane.label.pixmap().width()<=source.width()
    pane.original();assert pane.label.pixmap().size()==source.size()
    pane.change_zoom(.8);assert pane.source.size()==source.size() and pane.label.pixmap().width()==992
    pane.fit();pane.resize(520,420);app.processEvents();assert pane.source.size()==source.size() and pane.label.pixmap().width()<=source.width()
    pane.close()

def test_result_image_keeps_high_resolution_source_when_fitted(app):
    pane=ResultImagePane();pane.resize(700,500);pane.show();app.processEvents()
    source=QPixmap(2480,1520);source.fill(QColor('#123456'));pane.set_source(source);app.processEvents()
    assert pane.source.size()==source.size()
    assert pane.label.pixmap().width()<source.width()
    pane.original();assert pane.label.pixmap().size()==source.size()
    pane.fit();assert pane.source.size()==source.size()
    pane.close()
