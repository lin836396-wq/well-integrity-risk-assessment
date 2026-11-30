"""Ownership-scoped Qt cleanup for UI tests; leave frozen root fixtures alone."""
import pytest


@pytest.fixture(autouse=True)
def release_test_owned_qt_windows(request):
    """Destroy this test's roots, not windows that existed before the test.

    close() only hides by default. Do not call it from teardown: its business
    confirmation dialog must be explicitly handled in the test which needs it.
    """
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from PySide6.QtWidgets import QApplication
    from shiboken6 import getCppPointer, isValid

    app = QApplication.instance()
    previous = {getCppPointer(w)[0] for w in app.topLevelWidgets()} if app else set()
    yield
    app = QApplication.instance()
    if app is None:
        return
    owned = [w for w in app.topLevelWidgets() if getCppPointer(w)[0] not in previous]
    timers = []
    for widget in owned:
        if not isValid(widget):
            continue
        for timer in widget.findChildren(QTimer):
            if timer.isActive():
                timers.append(timer)
                timer.stop()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    remaining = [w for w in owned if isValid(w)]
    remaining_timers = [t for t in timers if isValid(t) and t.isActive()]
    request.node.user_properties.append(("qt_owned_roots_after_cleanup", len(remaining)))
    assert not remaining and not remaining_timers, "test-owned Qt roots/timers survived teardown"
