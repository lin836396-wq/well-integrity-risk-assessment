"""Targeted acceptance for module cache invalidation and Module 6 lazy loading."""
from __future__ import annotations

import argparse
import json
import os
import shutil
from collections import Counter
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from leak_risk_desktop.trial_window import TrialMainWindow


def _copy_project(source: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    stem = source.stem
    for item in source.parent.glob(stem + ".*"):
        target = destination / item.name
        if item.is_dir():
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)
    return destination / source.name


def _count_calls(target, name: str, counter: Counter, key: str):
    original = getattr(target, name)

    def wrapped(*args, **kwargs):
        counter[key] += 1
        return original(*args, **kwargs)

    setattr(target, name, wrapped)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("--temp-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.temp_root.exists():
        shutil.rmtree(args.temp_root)
    first = _copy_project(args.project.resolve(), args.temp_root / "项目副本一")
    second = _copy_project(args.project.resolve(), args.temp_root / "项目副本二")

    app = QApplication.instance() or QApplication([])
    window = TrialMainWindow()
    assert window.open_project(first, readonly=True)
    app.processEvents()
    calls = Counter()
    _count_calls(window.m1_data, "reload", calls, "m1")
    _count_calls(window.results_framework, "reload", calls, "m6")
    _count_calls(window.results_framework.overview, "reload", calls, "overview")
    _count_calls(window.results_framework.dynamic_page, "reload", calls, "dynamic")

    window.navigate(6);app.processEvents()
    assert calls["m6"] == 1 and calls["overview"] == 1 and calls["dynamic"] == 0
    assert window.results_framework.overview.context is not None
    window.navigate(0);window.navigate(6);app.processEvents()
    assert calls["m6"] == 1, calls

    window.results_framework.tabs.setCurrentIndex(1)
    window.results_framework.gas_tabs.setCurrentIndex(1)
    app.processEvents()
    assert calls["dynamic"] == 1
    assert window.results_framework.dynamic_page.reader is not None

    run_file = next((first.parent / (first.stem + ".internal_runs")).glob("*/state.json"))
    os.utime(run_file, None)
    window.navigate(0);window.navigate(6);app.processEvents()
    assert calls["m6"] == 2, calls
    assert calls["dynamic"] == 2 and window.results_framework.dynamic_page.reader is not None

    window.navigate(1);app.processEvents()
    assert calls["m1"] == 1
    window.navigate(0);window.navigate(1);app.processEvents()
    assert calls["m1"] == 1, calls
    database = first.with_suffix(".m1.sqlite")
    os.utime(database, None)
    window.navigate(0);window.navigate(1);app.processEvents()
    assert calls["m1"] == 2, calls

    assert window.open_project(second, readonly=True)
    app.processEvents();window.navigate(1);app.processEvents()
    assert calls["m1"] == 3, calls
    window.navigate(6);app.processEvents()
    assert calls["m6"] == 3 and calls["overview"] == 2, calls
    assert window.results_framework.overview.context is not None

    report = {
        "calls": dict(calls),
        "lazy_dynamic_loaded_on_demand": True,
        "unchanged_reentry_skipped": True,
        "m1_file_change_invalidated": True,
        "result_file_change_invalidated": True,
        "project_switch_invalidated": True,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    window.close();window.deleteLater();app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
