"""V82 UI/adapter guards for duplicate and unchanged region saves."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import shutil

import pytest
from PIL import Image
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
from leak_risk_desktop.m1_region import M1UiError
from leak_risk_desktop.workspace import WorkspaceSession
from modules.module1_basic_data.region_service import RegionAggregateService


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, app):
    image = tmp_path / "source.png"
    Image.new("RGB", (100, 50), "navy").save(image)
    session = WorkspaceSession()
    session.create("V82区域测试")
    session.save(tmp_path / "workspace.json")
    window = M1AggregateMainWindow()
    window.session.open(session.path)
    window.reset_context()
    page = window.m1_data
    page.new_region()
    page.region_name.setText("区域一")
    page.image_path.setText(str(image))
    page.east_west.setText("1000")
    page.north_south.setText("500")
    page.north_up.setChecked(True)
    page.pending_control = (50.0, 25.0)
    page.control_x.setText("500")
    page.control_y.setText("250")
    page.longitude.setText("105")
    page.latitude.setText("30")
    page.origin.setCurrentIndex(page.origin.findData("development_synthetic"))
    return window, page, image


def close_window(window, app):
    page = window.m1_data
    page.region_dirty = False
    page.well_dirty = False
    window.confirm_unsaved = lambda: "discard"
    window.close()
    app.processEvents()


def persistent_counts(page):
    with page.manager._aggregate_service() as service:
        return {
            table: service.repository.db.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]
            for table in (
                "region_aggregates",
                "region_members",
                "region_edges",
                "assets",
                "region_save_operations",
            )
        }


ONE_SAVE = {
    "region_aggregates": 1,
    "region_members": 4,
    "region_edges": 6,
    "assets": 1,
    "region_save_operations": 1,
}


def test_page_reentrant_save_calls_manager_once(tmp_path, app, monkeypatch):
    window, page, _ = make_window(tmp_path, app)
    real = page.manager.create_region
    calls = []

    def reentrant(value):
        calls.append(1)
        assert page.save_region() == "busy"
        return real(value)

    monkeypatch.setattr(page.manager, "create_region", reentrant)
    try:
        assert page.save_region() == "saved"
        assert calls == [1]
        assert persistent_counts(page) == ONE_SAVE
    finally:
        close_window(window, app)


def test_unchanged_save_skips_adapter_and_persistence(tmp_path, app, monkeypatch):
    window, page, _ = make_window(tmp_path, app)
    try:
        assert page.save_region() == "saved"
        before = persistent_counts(page)
        monkeypatch.setattr(
            page.manager,
            "update_region",
            lambda *a, **k: (_ for _ in ()).throw(
                AssertionError("unchanged UI save reached adapter")
            ),
        )
        assert page.save_region() == "no_change"
        assert persistent_counts(page) == before == ONE_SAVE
    finally:
        close_window(window, app)


def test_success_disables_save_and_edit_enables_it(tmp_path, app):
    window, page, _ = make_window(tmp_path, app)
    try:
        assert page.save_region() == "saved"
        assert not page.region_dirty
        assert not page.save_region_button.isEnabled()
        page.region_name.setText("区域二")
        assert page.region_dirty
        assert page.save_region_button.isEnabled()
        page.region_name.setText("区域一")
        assert not page.region_dirty
        assert not page.save_region_button.isEnabled()
    finally:
        close_window(window, app)


@pytest.mark.parametrize(
    "change",
    [
        lambda page: page.region_name.setText("修改名称"),
        lambda page: page.east_west.setText("1001"),
        lambda page: page.north_south.setText("501"),
        lambda page: page.north_up.setChecked(False),
        lambda page: page.coordinate_type.setCurrentIndex(
            page.coordinate_type.findData("WGS84")
        ),
        lambda page: page.longitude.setText("105.1"),
        lambda page: page.latitude.setText("30.1"),
        lambda page: page._control_clicked(51.0, 24.0),
    ],
)
def test_each_engineering_field_marks_saved_region_changed(tmp_path, app, change):
    window, page, _ = make_window(tmp_path, app)
    try:
        assert page.save_region() == "saved"
        change(page)
        assert page.region_dirty
        assert page.save_region_button.isEnabled()
    finally:
        close_window(window, app)


def test_map_view_actions_and_hover_do_not_mark_changed(tmp_path, app):
    window, page, _ = make_window(tmp_path, app)
    try:
        assert page.save_region() == "saved"
        page.region_map.scale(2.0, 2.0)
        page.region_map.translate(10.0, -5.0)
        page._hover_region(50.0, 25.0, 500.0, 250.0)
        page.region_map.fit_map()
        assert not page.region_dirty
        assert not page.save_region_button.isEnabled()
    finally:
        close_window(window, app)


def test_same_image_bytes_at_other_path_are_not_a_change(tmp_path, app):
    window, page, image = make_window(tmp_path, app)
    try:
        assert page.save_region() == "saved"
        duplicate = tmp_path / "same.png"
        shutil.copyfile(image, duplicate)
        page.image_path.setText(str(duplicate))
        assert not page.region_dirty
        assert not page.save_region_button.isEnabled()
        assert page.save_region() == "no_change"
        assert persistent_counts(page) == ONE_SAVE
    finally:
        close_window(window, app)


def test_failure_keeps_dirty_and_retry_available(tmp_path, app, monkeypatch):
    window, page, _ = make_window(tmp_path, app)
    real = page.manager.update_region
    try:
        assert page.save_region() == "saved"
        page.region_name.setText("修改后重试")
        monkeypatch.setattr(
            page.manager,
            "update_region",
            lambda *a, **k: (_ for _ in ()).throw(OSError("injected failure")),
        )
        assert page.save_region() == "failed"
        assert page.region_dirty
        assert page.save_region_button.isEnabled()
        assert page.save_region_button.text() != "保存中…"
        monkeypatch.setattr(page.manager, "update_region", real)
        assert page.save_region() == "saved"
        assert not page.region_dirty
    finally:
        close_window(window, app)


def test_postcommit_cleanup_failure_is_ui_success_and_clean(tmp_path, app, monkeypatch):
    window, page, _ = make_window(tmp_path, app)
    original_unlink = Path.unlink

    def fail_pending(path, *args, **kwargs):
        if path.suffix == ".pending":
            raise PermissionError("persistent receipt cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_pending)
    try:
        assert page.save_region() == "saved"
        assert not page.region_dirty
        assert not page.save_region_button.isEnabled()
        assert persistent_counts(page) == ONE_SAVE
        assert page.save_region() == "no_change"
        assert persistent_counts(page) == ONE_SAVE
    finally:
        close_window(window, app)


def test_stale_project_callback_does_not_replace_current_page(tmp_path, app, monkeypatch):
    window, page, _ = make_window(tmp_path, app)
    real = page.manager.create_region

    def switch_project(value):
        result = real(value)
        window.session.create("切换后的项目")
        window.session.save(tmp_path / "other.json")
        return result

    monkeypatch.setattr(page.manager, "create_region", switch_project)
    try:
        assert page.save_region() == "stale"
        assert page.region is None
        assert all(message.code != "region_saved" for message in window.session.messages)
    finally:
        close_window(window, app)


def test_adapter_reentrant_direct_call_is_rejected(tmp_path, app, monkeypatch):
    window, page, _ = make_window(tmp_path, app)
    value = page._region_value()
    real_data = page.manager._data
    nested = []

    def reenter(service, aggregate):
        with pytest.raises(M1UiError) as caught:
            page.manager.create_region(value)
        nested.append(caught.value.code)
        return real_data(service, aggregate)

    monkeypatch.setattr(page.manager, "_data", reenter)
    try:
        page.manager.quality_origin = page.origin.currentData()
        result = page.manager.create_region(value)
        assert result is not None
        assert nested == ["save_in_progress"]
        assert persistent_counts(page) == ONE_SAVE
    finally:
        close_window(window, app)


def test_adapter_unchanged_update_does_not_open_service(tmp_path, app, monkeypatch):
    window, page, _ = make_window(tmp_path, app)
    try:
        assert page.save_region() == "saved"
        value = page._region_value()

        @contextmanager
        def forbidden_service(*args, **kwargs):
            raise AssertionError("unchanged adapter update opened service")
            yield

        monkeypatch.setattr(page.manager, "_aggregate_service", forbidden_service)
        assert page.manager.update_region(page.region.project.ref, value) == page.region
        assert page.manager.last_region_save_disposition == "no_change"
    finally:
        close_window(window, app)


def test_restart_opens_saved_region_unchanged(tmp_path, app):
    window, page, _ = make_window(tmp_path, app)
    workspace = window.session.path
    try:
        assert page.save_region() == "saved"
    finally:
        close_window(window, app)

    reopened = M1AggregateMainWindow()
    try:
        reopened.session.open(workspace)
        reopened.reset_context()
        reopened.m1_data.reload()
        assert reopened.m1_data.region is not None
        assert not reopened.m1_data.region_dirty
        assert not reopened.m1_data.save_region_button.isEnabled()
        assert reopened.m1_data.save_region() == "no_change"
        assert persistent_counts(reopened.m1_data) == ONE_SAVE
    finally:
        close_window(reopened, app)


def test_real_change_creates_exactly_one_update(tmp_path, app):
    window, page, _ = make_window(tmp_path, app)
    try:
        assert page.save_region() == "saved"
        page.region_name.setText("区域更新")
        assert page.save_region() == "saved"
        assert persistent_counts(page) == {
            "region_aggregates": 1,
            "region_members": 4,
            "region_edges": 6,
            "assets": 2,
            "region_save_operations": 2,
        }
        assert page.save_region() == "no_change"
        assert persistent_counts(page)["assets"] == 2
    finally:
        close_window(window, app)
