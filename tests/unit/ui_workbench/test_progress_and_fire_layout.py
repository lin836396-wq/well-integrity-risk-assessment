"""Focused UI checks for truthful task progress and compact M4 forms."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from leak_risk_desktop.trial_service import TrialRuns, loads
from leak_risk_desktop.trial_window import FirePage, TasksPage


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


class _Host:
    def __init__(self):
        self.session = SimpleNamespace(path=None, document=None)
        self.scenarios = SimpleNamespace(dirty=False)
        self._m3_preferred_snapshot = None

    @staticmethod
    def safe(function):
        return function()

    @staticmethod
    def navigate(_index):
        return None

    @staticmethod
    def clear_current_error(_index):
        return None


def test_progress_bar_never_invents_solver_percentage(app):
    page = TasksPage(_Host())
    page.timer.stop()
    try:
        page._render_progress({"status": "queued", "message": "等待计算"})
        assert (page.progress.minimum(), page.progress.maximum()) == (0, 100)
        assert page.progress.value() == 1
        assert page.progress.format() == "1% · 正在准备输入"

        page._render_progress({"status": "running", "stage": "正在执行计算"})
        assert (page.progress.minimum(), page.progress.maximum()) == (0, 0)
        assert page.progress.format() == "正在执行计算"

        page._render_progress({
            "status": "running", "stage": "正在执行计算",
            "message": "已完成动态浓度帧：5/10",
            "work_progress": {"percent": 43, "completed": 5, "total": 10, "unit": "结果单元"},
        })
        assert (page.progress.minimum(), page.progress.maximum()) == (0, 100)
        assert page.progress.value() == 43
        assert page.progress.format() == "43% · 正在执行计算"

        # Completed result counts are not solve progress and must not turn the
        # save/check stages into a premature 100% task.
        page._render_progress({
            "status": "running", "stage": "正在保存结果",
            "progress": {"kind": "frames", "frames": 31},
        })
        assert (page.progress.minimum(), page.progress.maximum()) == (0, 0)
        assert page.progress.format() == "正在保存结果"

        page._render_progress({"status": "succeeded", "stage": "已完成"})
        assert page.progress.value() == 100
        assert page.progress.format() == "100% · 计算完成"

        page._render_progress({
            "status": "failed", "stage": "正在执行计算",
            "message": "正在执行计算未完成：输入不合法",
        })
        assert page.progress.value() == 0
        assert "计算失败" in page.progress.format()
        assert "计算完成" not in page.progress.format()

        page._render_progress({"status": "cancelled", "message": "用户已取消"})
        assert page.progress.format() == "计算已取消"
    finally:
        page.close()


def test_trial_run_publishes_only_persisted_real_stages(tmp_path):
    runs=TrialRuns.__new__(TrialRuns);runs.root=tmp_path;runs.owner="owner";runs.path=tmp_path/"workspace.json"
    task="a"*32;folder=tmp_path/task;folder.mkdir()
    request={"task_id":task,"kind":"m3","model":"gaussian_briggs_v1.1","metadata":{}}
    runs.request=lambda _task:request
    runs.read=lambda _task:(request,loads((folder/"state.json").read_text(encoding="utf-8")))
    def compute(_request,_folder,callback):
        for completed in range(1,4):
            callback({"completed":completed,"total":3,"unit":"测试单元","message":f"单元 {completed}/3"})
        return {"payload":{"x_global_m":[[0.0]]}},(),{}
    runs._compute=compute
    events=[]
    def capture(value):
        persisted=loads((folder/"state.json").read_text(encoding="utf-8"))
        assert persisted==value
        events.append(value)
    _request,state=runs.execute(task,progress_callback=capture)
    assert state["status"]=="succeeded"
    assert list(dict.fromkeys(event.get("stage") for event in events))==[
        "正在准备输入","正在启动模型","正在执行计算",
        "正在保存结果","正在核对结果完整性","已完成",
    ]
    percentages=[event["work_progress"]["percent"] for event in events if "work_progress" in event]
    assert percentages==sorted(percentages)
    assert percentages[0]==1 and percentages[-1]==100
    assert len({value for value in percentages if 8<value<80})>=3


@pytest.mark.parametrize("mode", ["jet_fire", "fireball", "vce"])
def test_fire_forms_reflow_without_changing_fields(mode, app):
    page = FirePage(_Host())
    try:
        index = page.mode.findData(mode)
        page.mode.setCurrentIndex(index)
        page.resize(1220, 850)
        page.show(); app.processEvents()
        expected = [name for name in page.cls.model_fields if name in page.editors]
        assert list(page.editors) == expected
        assert page._form_columns == 2
        assert all(editor.maximumWidth()<=420 for editor in page.editors.values())
        assert all(layout.count() == len(page.group_fields[key]) * 2
                   for key, layout in page.group_layouts.items())

        page.resize(760, 850); app.processEvents()
        assert page._form_columns == 1
        for layout in page.group_layouts.values():
            positions = [layout.getItemPosition(i) for i in range(layout.count())]
            assert all(column <= 1 for _row, column, _row_span, _column_span in positions)
        assert list(page.editors) == expected
    finally:
        page.close()
