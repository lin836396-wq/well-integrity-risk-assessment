"""Phase-1 M1 UI preflight and frozen-boundary regression tests."""
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m1_region import M1RegionManager, M1UiError, RegionInput, pixel_to_local, local_to_pixel
from leak_risk_desktop.workspace import WorkspaceSession


@pytest.mark.parametrize(
    "u,v,x,y",
    [(0.0, 0.0, 0.0, 500.0), (100.0, 50.0, 1000.0, 0.0), (50.0, 25.0, 500.0, 250.0), (12.5, 40.0, 125.0, 100.0)],
)
def test_original_pixel_to_local_coordinates_invert_vertical_axis(u, v, x, y):
    assert pixel_to_local(u, v, 100, 50, 1000.0, 500.0) == pytest.approx((x, y))
    assert local_to_pixel(x, y, 100, 50, 1000.0, 500.0) == pytest.approx((u, v))


def test_new_region_fails_before_asset_or_database_write(tmp_path):
    image = QImage(100, 50, QImage.Format.Format_RGB32); image.fill(QColor("navy"))
    source = tmp_path / "map.png"; assert image.save(str(source)); before = source.read_bytes()
    session = WorkspaceSession(); session.create("M1 UI边界测试"); session.save(tmp_path / "workspace.json")
    manager = M1RegionManager(session)
    value = RegionInput(region_name="测试区块", image_path=str(source), east_west_m=1000.0, north_south_m=500.0, north_up=True, coordinate_type="CGCS2000", control_pixel_u=50.0, control_pixel_v=25.0, control_longitude_deg=105.0, control_latitude_deg=30.0)
    with pytest.raises(M1UiError, match="同一批新建草稿") as caught:
        manager.create_region(value)
    assert caught.value.code == "draft_dependency_workflow_required"
    assert source.read_bytes() == before
    assert session.document.m1_database is None and session.document.asset_root is None
    assert not (tmp_path / "workspace.m1.sqlite").exists()
    assert not (tmp_path / "workspace.assets").exists()


def test_five_section_shell_is_honest_and_new_region_disabled(tmp_path, monkeypatch):
    from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
    app = QApplication.instance() or QApplication([])
    window = M1AggregateMainWindow(); window.session.create("M1 UI边界测试"); window.session.save(tmp_path / "workspace.json"); window.reset_context(); window.navigate(1); app.processEvents()
    # The current entry uses the aggregate service, not the V77 prototype.
    # The separate manager test above still proves the old dependency guard.
    assert [window.m1_data.tabs.tabText(i) for i in range(window.m1_data.tabs.count())] == ["区域与地图", "井站管理", "天然气组成", "气象与风况", "人口与敏感目标", "监测点"]
    assert window.m1_data.new_region_button.isEnabled()
    window.m1_data.new_region_button.click()
    assert window.m1_data.region is None and window.m1_data.region_name.text() == ""
    for index, page in ((2, window.m1_data.gas_page), (3, window.m1_data.weather_page), (4, window.m1_data.population_page)):
        assert window.m1_data.tabs.widget(index) is page
        assert page.manager is not None
    # Scope the explicit discard to this test's blank form cleanup. Dialog
    # confirmation/cancellation themselves remain covered by the V119 tests.
    monkeypatch.setattr(window.m1_data, "_choose_unsaved_action", lambda changes: "discard")
    window.confirm_unsaved = lambda: "discard"; window.close(); app.processEvents()

