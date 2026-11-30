"""Measure real module switching cost without running any solver."""
from __future__ import annotations

import argparse
import json
import os
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from leak_risk_desktop.trial_window import TrialMainWindow


def _instrument(target, name: str, totals, counts):
    original = getattr(target, name)
    label = f"{target.__class__.__name__}.{name}"

    def measured(*args, **kwargs):
        started = time.perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            totals[label] += time.perf_counter() - started
            counts[label] += 1

    setattr(target, name, measured)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    if not window.open_project(args.project, readonly=True):
        raise RuntimeError(f"无法打开性能测试项目：{args.project}")
    app.processEvents()

    totals = defaultdict(float)
    counts = defaultdict(int)
    targets = (
        (window.m1_data, "reload"),
        (window.scenarios, "reload_history"),
        (window.trial_tasks, "reload"),
        (window.fire_page, "reload"),
        (window.risk_page, "reload"),
        (window.results_framework, "reload"),
        (window.results_framework.overview, "reload"),
        (window.results_framework.steady_page, "reload"),
        (window.results_framework.dynamic_page, "reload"),
        (window.trial_results, "reload"),
    )
    for target, name in targets:
        _instrument(target, name, totals, counts)

    labels = {0: "项目工作台", 1: "基础数据管理", 2: "场景设置", 3: "扩散计算", 4: "火灾爆炸", 5: "风险评价", 6: "结果展示"}

    def pass_once():
        rows = []
        for index in (1, 2, 3, 4, 5, 6, 0):
            started = time.perf_counter()
            window.navigate(index)
            app.processEvents()
            rows.append({"module": labels[index], "seconds": round(time.perf_counter() - started, 6)})
        return rows

    report = {
        "project": str(args.project.resolve()),
        "first": pass_once(),
        "repeat": pass_once(),
        "reloads": None,
    }
    report["reloads"] = {
        key: {"calls": counts[key], "seconds": round(totals[key], 6)}
        for key in sorted(totals)
    }
    window.close()
    app.processEvents()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
