"""Raster-only engineering map canvas for Module 1 UI."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsLineItem, QGraphicsPixmapItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView

from .m1_region import MapMetadata, local_to_pixel, pixel_to_local
from .visual_theme import theme_colors


class EngineeringMapView(QGraphicsView):
    pointHovered = Signal(float, float, float, float)
    pointClicked = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.on_visual_theme_changed(None)
        self._pixmap: QGraphicsPixmapItem | None = None
        self._metadata: MapMetadata | None = None
        self._crosshair: tuple[QGraphicsLineItem, QGraphicsLineItem] | None = None
        self._markers: list[QGraphicsEllipseItem | QGraphicsSimpleTextItem] = []
        self._space = False
        self._panning = False
        self._pan_origin = QPoint()
        self._click_enabled = False

    def on_visual_theme_changed(self, _theme):
        self.setBackgroundBrush(QColor(theme_colors(_theme)["window"]))

    @property
    def metadata(self) -> MapMetadata | None:
        return self._metadata

    def set_click_enabled(self, enabled: bool) -> None:
        self._click_enabled = bool(enabled)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)

    def clear_map(self) -> None:
        self.scene().clear()
        self._pixmap = None
        self._metadata = None
        self._crosshair = None
        self._markers = []
        self.resetTransform()

    def set_map(self, path: str | Path, metadata: MapMetadata) -> None:
        pixmap = QPixmap(str(path))
        if pixmap.isNull() or pixmap.width() != metadata.pixel_width or pixmap.height() != metadata.pixel_height:
            raise ValueError("底图无法回读或像素尺寸与标定记录不一致")
        self.clear_map()
        self._metadata = metadata
        self._pixmap = self.scene().addPixmap(pixmap)
        self.scene().setSceneRect(0, 0, metadata.pixel_width, metadata.pixel_height)
        pen = QPen(QColor("#18a999"), 0)
        self._crosshair = (self.scene().addLine(0, 0, 0, metadata.pixel_height, pen), self.scene().addLine(0, 0, metadata.pixel_width, 0, pen))
        for line in self._crosshair:
            line.setZValue(10)
            line.setVisible(False)
        self.fit_map()

    def set_preview_image(self, path: str | Path) -> None:
        """Show an imported raster before engineering dimensions are entered.

        The preview deliberately has no :class:`MapMetadata`, so cursor
        coordinates and point selection remain unavailable until the user has
        supplied the real map dimensions.  This keeps display pixels separate
        from engineering coordinates while removing the old extra preview
        action.
        """
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            raise ValueError("底图无法读取")
        self.clear_map()
        self._pixmap = self.scene().addPixmap(pixmap)
        self.scene().setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self.fit_map()

    def set_wells(self, wells: tuple[tuple[str, float, float], ...]) -> None:
        for item in self._markers:
            self.scene().removeItem(item)
        self._markers = []
        if self._metadata is None:
            return
        pen = QPen(QColor("#ffffff"), 0)
        for name, x_m, y_m in wells:
            try:
                u, v = local_to_pixel(x_m, y_m, self._metadata.pixel_width, self._metadata.pixel_height, self._metadata.east_west_m, self._metadata.north_south_m)
            except ValueError:
                continue
            marker = self.scene().addEllipse(u - 5, v - 5, 10, 10, pen, QColor("#e45c4f"))
            marker.setZValue(8)
            text = self.scene().addSimpleText(name)
            text.setBrush(QColor("#ffffff"))
            text.setPos(u + 7, v - 15)
            text.setZValue(8)
            self._markers.extend((marker, text))

    def fit_map(self) -> None:
        if self._pixmap is not None:
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def original_scale(self) -> None:
        self.resetTransform()

    def fit_wells(self) -> None:
        markers = [item for item in self._markers if isinstance(item, QGraphicsEllipseItem)]
        if not markers:
            self.fit_map()
            return
        rect = markers[0].sceneBoundingRect()
        for item in markers[1:]:
            rect = rect.united(item.sceneBoundingRect())
        rect.adjust(-25, -25, 25, 25)
        self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)

    def engineering_from_viewport(self, point: QPoint) -> tuple[float, float, float, float]:
        if self._metadata is None:
            raise ValueError("尚未加载底图")
        scene_point = self.mapToScene(point)
        u = min(max(scene_point.x(), 0.0), float(self._metadata.pixel_width))
        v = min(max(scene_point.y(), 0.0), float(self._metadata.pixel_height))
        x_m, y_m = pixel_to_local(u, v, self._metadata.pixel_width, self._metadata.pixel_height, self._metadata.east_west_m, self._metadata.north_south_m)
        return u, v, x_m, y_m

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap is None:
            return super().wheelEvent(event)
        factor = 1.18 if event.angleDelta().y() > 0 else 1 / 1.18
        prospective = self.transform().m11() * factor
        if 0.03 <= prospective <= 100:
            self.scale(factor, factor)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            self._space = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            self._space = False
            self._panning = False
            self.viewport().setCursor(Qt.CursorShape.CrossCursor if self._click_enabled else Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton or (self._space and event.button() == Qt.MouseButton.LeftButton):
            self._panning = True
            self._pan_origin = event.position().toPoint()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._click_enabled and self._metadata is not None:
            u, v, _, _ = self.engineering_from_viewport(event.position().toPoint())
            self.pointClicked.emit(u, v)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            delta = event.position().toPoint() - self._pan_origin
            self._pan_origin = event.position().toPoint()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        if self._metadata is not None:
            u, v, x_m, y_m = self.engineering_from_viewport(event.position().toPoint())
            if self._crosshair is not None:
                self._crosshair[0].setLine(u, 0, u, self._metadata.pixel_height)
                self._crosshair[1].setLine(0, v, self._metadata.pixel_width, v)
                self._crosshair[0].setVisible(True)
                self._crosshair[1].setVisible(True)
            self.pointHovered.emit(u, v, x_m, y_m)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._panning and event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.LeftButton):
            self._panning = False
            self.viewport().setCursor(Qt.CursorShape.CrossCursor if self._click_enabled else Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)
