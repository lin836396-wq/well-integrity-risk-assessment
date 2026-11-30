"""V83 user-facing Module 1 region/station UI checks."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QLabel,
)

from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(tmp_path, app):
    image = tmp_path / "north-up.png"
    Image.new("RGB", (100, 50), "#234a67").save(image)
    window = M1AggregateMainWindow()
    window.session.create("试用区块")
    window.session.save(tmp_path / "workspace.json")
    window.reset_context()
    window.navigate(1)
    window.show()
    app.processEvents()
    try:
        yield window, window.m1_data, image
    finally:
        page = window.m1_data
        page.region_dirty = False
        page.well_dirty = False
        window.confirm_unsaved = lambda: "discard"
        window.close()
        app.processEvents()


def fill_valid_region(page, image: Path):
    page.new_region()
    page.region_name.setText("北区")
    page.image_path.setText(str(image))
    page.east_west.setText("1000")
    page.north_south.setText("500")
    page.north_up.setChecked(True)
    page.coordinate_type.setCurrentIndex(page.coordinate_type.findData("CGCS2000"))
    page.pending_control = (50.0, 25.0)
    page.control_x.setText("500")
    page.control_y.setText("250")
    page.longitude.setText("105")
    page.latitude.setText("30")
    page.origin.setCurrentIndex(page.origin.findData("development_synthetic"))


def visible_texts(page):
    values = [page.tabs.tabText(i) for i in range(page.tabs.count())]
    values.extend(widget.text() for widget in page.findChildren(QLabel) if widget.isVisibleTo(page))
    values.extend(widget.text() for widget in page.findChildren(QAbstractButton) if widget.isVisibleTo(page))
    values.extend(widget.title() for widget in page.findChildren(QGroupBox) if widget.isVisibleTo(page))
    for combo in page.findChildren(QComboBox):
        if combo.isVisibleTo(page):
            values.extend(combo.itemText(i) for i in range(combo.count()))
    return "\n".join(values)


def test_five_columns_and_user_facing_actions(ui):
    _window, page, _image = ui
    assert [page.tabs.tabText(i) for i in range(page.tabs.count())] == [
        "区域与地图",
        "井站管理",
        "天然气组成",
        "气象与风况",
        "人口与敏感目标",
        "监测点",
    ]
    texts = visible_texts(page)
    page.tabs.setCurrentIndex(1)
    QApplication.processEvents()
    texts += "\n" + visible_texts(page)
    for required in (
        "新建区域",
        "导入底图",
        "标记基准井站",
        "保存区域",
        "取消",
        "区域内井站",
        "添加井站",
        "编辑井站",
        "删除井站",
        "在地图上标记",
    ):
        assert required in texts
    for removed in (
        "预览并点选定位基准井站",
        "保存区块和定位基准井站",
        "检查区域完整性",
        "创建区域修订版本",
    ):
        assert removed not in texts


def test_visible_ui_hides_developer_terms(ui):
    _window, page, _image = ui
    banned = (
        "聚合草稿",
        "修订版本",
        "发布包",
        "Manifest",
        "指纹",
        "UUID",
        "请求标识",
        "事务",
        "工件",
        "精确依赖",
        "数据库表",
        "screening_only",
        "validated",
        "formal",
        "控制井",
        "井口",
    )
    texts = visible_texts(page)
    assert not [word for word in banned if word in texts]


def test_new_region_is_blank_focused_and_north_up(ui):
    _window, page, _image = ui
    page.new_region()
    QApplication.processEvents()
    assert page.region is None
    assert page.region_name.text() == ""
    assert page.region_name.hasFocus()
    assert page.north_up.isChecked()
    assert page.save_region_button.text() == "保存区域"


def test_import_immediately_previews_without_engineering_coordinates(ui, monkeypatch):
    _window, page, image = ui
    page.new_region()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(image), "PNG"))
    page.pick_image()
    assert page.region_map._pixmap is not None
    assert page.region_map.metadata is None
    assert page.pending_control is None
    page.east_west.setText("1000")
    page.north_south.setText("500")
    page.preview_button.click()
    assert page.region_map.metadata is not None
    assert page.region_map._click_enabled


def test_control_station_click_generates_read_only_local_coordinates(ui):
    _window, page, image = ui
    fill_valid_region(page, image)
    page.preview_region()
    page._control_clicked(25.0, 10.0)
    assert page.control_x.isReadOnly() and page.control_y.isReadOnly()
    assert float(page.control_x.text()) == pytest.approx(250.0)
    assert float(page.control_y.text()) == pytest.approx(400.0)
    assert page.control_name.text() == "定位基准井站"
    assert page.control_name.isReadOnly()


@pytest.mark.parametrize(
    ("prepare", "message"),
    [
        (lambda page, image: None, "请填写区域名称。"),
        (lambda page, image: page.region_name.setText("北区"), "请导入底图。"),
        (
            lambda page, image: (page.region_name.setText("北区"), page.image_path.setText(str(image))),
            "请填写地图实际尺寸。",
        ),
        (
            lambda page, image: (
                page.region_name.setText("北区"), page.image_path.setText(str(image)),
                page.east_west.setText("1000"), page.north_south.setText("500"),
            ),
            "请标记基准井站。",
        ),
    ],
)
def test_save_reports_first_missing_engineering_field(ui, prepare, message):
    window, page, image = ui
    page.new_region()
    prepare(page, image)
    assert page.save_region() == "failed"
    assert window.session.messages[-1].text == message


def test_valid_save_reopen_and_station_list_are_user_facing(ui):
    _window, page, image = ui
    fill_valid_region(page, image)
    assert page.save_region() == "saved"
    assert page.region_list.item(0).text() == "北区"
    assert page.save_region_button.text() == "保存修改"
    assert not page.save_region_button.isEnabled()
    assert page.well_list.count() == 1
    label = page.well_list.item(0).text()
    assert "定位基准井站" in label and "X 500.000 m" in label and "基准井站" in label
    assert "v1" not in label and "草稿" not in label
    page.reload()
    assert page.region_name.text() == "北区"
    assert not page.region_dirty


def test_control_station_delete_is_protected_with_plain_language(ui):
    window, page, image = ui
    fill_valid_region(page, image)
    assert page.save_region() == "saved"
    page.select_well(0)
    assert not page.delete_well_button.isEnabled()
    page.delete_well()
    assert any("基准井站不能直接删除" in message.text for message in window.session.messages)


def test_map_view_operations_do_not_dirty_saved_region(ui):
    _window, page, image = ui
    fill_valid_region(page, image)
    assert page.save_region() == "saved"
    page.region_map.scale(1.5, 1.5)
    page.region_map.translate(12.0, -4.0)
    page._hover_region(50.0, 25.0, 500.0, 250.0)
    page.region_map.fit_map()
    assert not page.region_dirty
    assert not page.save_region_button.isEnabled()
