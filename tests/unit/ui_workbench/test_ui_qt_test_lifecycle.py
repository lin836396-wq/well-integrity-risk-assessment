"""Repeated real themed windows in one process; teardown owns only its roots."""
import time
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid
from leak_risk_desktop.window import MainWindow

_prior = []


@pytest.mark.parametrize("iteration", range(12))
def test_repeated_themed_windows_release_owned_roots(iteration, monkeypatch, request):
    import leak_risk_desktop.window as window_module
    app = QApplication.instance() or QApplication([])
    assert all(not isValid(item) for item in _prior)
    _prior.clear()
    before = len(app.topLevelWidgets())
    durations = []
    original = window_module.apply_application_theme

    def timed_theme(value):
        start = time.perf_counter()
        result = original(value)
        durations.append(time.perf_counter() - start)
        return result

    monkeypatch.setattr(window_module, "apply_application_theme", timed_theme)
    window = MainWindow()
    window.show()
    app.processEvents()
    window.close()
    timers = [t for t in window.findChildren(QTimer) if t.isActive()]
    assert timers  # Reproduce the real close-without-destroy condition.
    _prior.extend([window, *timers])
    request.node.user_properties.extend([
        ("roots_before", before), ("theme_seconds", durations),
        ("active_timers_before_cleanup", len(timers)),
    ])
    print(f"lifecycle iteration={iteration} roots_before={before} theme_seconds={durations} active_timers_before_cleanup={len(timers)}")
