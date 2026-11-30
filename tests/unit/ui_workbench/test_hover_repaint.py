"""Hover damage must not enter QtAgg's fractional-DPI partial-copy path."""
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from leak_risk_desktop.concentration_hover import ConcentrationPopup


@pytest.mark.parametrize('operation', ['move', 'resize', 'hide'])
def test_popup_restores_entire_current_buffer_without_rendering(operation, monkeypatch):
    app = QApplication.instance() or QApplication([])

    class Canvas(FigureCanvasQTAgg):
        def paintEvent(self, event):
            paints.append(QRect(event.rect()))
            super().paintEvent(event)

    paints = []
    canvas = Canvas(Figure(figsize=(6, 4)))
    canvas.resize(600, 400)
    ax = canvas.figure.subplots()
    ax.set_facecolor('#334455')
    ax.plot([0, 1], [1, 0])
    popup = ConcentrationPopup(canvas)
    canvas.show()

    def flush():
        for _ in range(4):
            app.processEvents()

    try:
        flush()
        popup.display('value: 1.00 vol%', QPoint(123, 117))
        flush()
        # The saved background must also follow a new view/layer render.
        ax.set_xlim(.2, .8)
        ax.set_facecolor('#556677')
        canvas.draw()
        flush()
        pixels = np.asarray(canvas.buffer_rgba()).copy()
        paints.clear()

        def forbidden(*args, **kwargs):
            pytest.fail('hover must repaint the current buffer, not render the figure')

        monkeypatch.setattr(canvas, 'draw', forbidden)
        monkeypatch.setattr(canvas, 'draw_idle', forbidden)
        if operation == 'move':
            popup.display(popup.text(), QPoint(277, 203))
        elif operation == 'resize':
            popup.display('value: 1.23456789 vol%\nsecond line', QPoint(123, 117))
        else:
            popup.hide()
        flush()
        assert paints, 'the old popup area was not repainted'
        assert all(rect == canvas.rect() for rect in paints), paints
        np.testing.assert_array_equal(canvas.buffer_rgba(), pixels)
        assert popup.isHidden() == (operation == 'hide')
    finally:
        canvas.close()
        canvas.deleteLater()
