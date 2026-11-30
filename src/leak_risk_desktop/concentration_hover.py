"""Read-only concentration queries, prepared once per selected result plane.

The existing steady monitor sampler is authoritative. No coloured image,
display smoothing, latest M1 composition, or solver is used here.
"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QLabel

from .gas_contours import volume_factor
from .m6_result_layers import _steady_rectilinear_axes, sample_prepared_grid
from .visual_theme import theme_colors

NOT_PROVIDED = '当前结果未提供'
NO_BASIS = '缺少换算依据'
OUTSIDE = '超出计算范围'
INVALID = '无有效数据'


def number_text(value):
    """Keep real zero; do not round a positive trace concentration to zero."""
    return f'{value:.2e}' if value != 0 and float(f'{value:.2f}') == 0 else f'{value:.2f}'


class ConcentrationQuery:
    def __init__(self, result):
        self.result = result
        self.grids = {}
        self.factors = {}
        keys = ('gas', 'gas_mass') if result is not None and 'gas_mass' in result.layers else ('gas', 'h2s')
        for key in keys:
            layer = result.layers.get(key) if result is not None else None
            if layer is None:
                continue
            self.grids[key], _reason = _steady_rectilinear_axes(layer)
            if key == 'gas':
                # Mass-to-volume conversion must already be bound to the
                # immutable result's input snapshot by its provider.
                if layer.unit in ('kg/m³', 'kg/m3', 'mg/m³', 'mg/m3'):
                    factor = layer.volume_percent_factor
                else:
                    try:
                        factor = volume_factor(layer.unit)
                    except ValueError:
                        factor = None
            elif key == 'h2s':
                # No H2S synthesis from a new composition or assumed state.
                factor = {'mg/m³': 1., 'mg/m3': 1., 'kg/m³': 1.e6, 'kg/m3': 1.e6}.get(layer.unit)
            else:
                factor = {'kg/m³': 1., 'kg/m3': 1., 'mg/m³': 1.e-6, 'mg/m3': 1.e-6}.get(layer.unit)
            self.factors[key] = factor if factor is not None and math.isfinite(factor) and factor > 0 else None

    def value_text(self, key, x, y):
        if key not in self.grids:
            return NOT_PROVIDED
        grid = self.grids[key]
        if grid is None:
            return INVALID
        if not math.isfinite(x) or not math.isfinite(y):
            return INVALID
        if not (grid[0][0] <= x <= grid[0][-1] and grid[1][0] <= y <= grid[1][-1]):
            return OUTSIDE
        value, _reason, interpolated = sample_prepared_grid(grid, x, y)
        if value is None:
            return INVALID
        factor = self.factors[key]
        if factor is None:
            return NO_BASIS
        converted = value * factor
        if not math.isfinite(converted):
            return INVALID
        unit = 'vol%' if key == 'gas' else ('kg/m³' if key == 'gas_mass' else 'mg/m³')
        return number_text(converted) + ' ' + unit

    def text(self, x, y):
        if 'gas_mass' in self.grids:
            return (f'X：{x:.2f} m　Y：{y:.2f} m\n'
                    '重气总体体积浓度：' + self.value_text('gas', x, y) + '\n'
                    '重气总体质量浓度：' + self.value_text('gas_mass', x, y))
        return ('天然气浓度：' + self.value_text('gas', x, y) + '\n'
                '硫化氢浓度：' + self.value_text('h2s', x, y))

    def details(self):
        if self.result is None:
            return '当前未选择可查询的扩散浓度结果。'
        lines = [f'浓度查询来源：{self.result.task_name}；评价高度 {self.result.evaluation_height_m:g} m。',
                 '读取原始浓度网格，节点直接取值，其间按原稳态监测点规则双线性插值；不跨未知点、不外推。']
        keys = ('gas', 'gas_mass') if 'gas_mass' in self.result.layers else ('gas', 'h2s')
        for key in keys:
            layer = self.result.layers.get(key)
            if layer is not None:
                basis = layer.volume_basis if key == 'gas' else layer.concentration_basis
                title = '重气总体体积浓度：' if key == 'gas' and 'gas_mass' in self.result.layers else ('重气总体质量浓度：' if key == 'gas_mass' else ('天然气：' if key == 'gas' else '硫化氢：'))
                lines.append(basis or title +
                             '沿用保存结果的浓度及单位；原结果未记录参考条件，不假定标准状态。')
        return '\n'.join(lines)


class ConcentrationPopup(QLabel):
    """Mouse-transparent overlay; repaint the current map buffer, never render it."""
    def __init__(self, canvas):
        super().__init__(canvas)
        self.setObjectName('OverviewConcentrationPopup')
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    def display(self, text, point):
        colors = theme_colors()
        style = (f'QLabel#OverviewConcentrationPopup {{background:{colors["floating"]};'
                 f'color:{colors["text"]};border:1px solid {colors["border"]};'
                 'border-radius:4px;padding:6px;}')
        if self.styleSheet() != style:
            self.setStyleSheet(style)
        if self.text() != text:
            self.setText(text)
            self.adjustSize()
        parent = self.parentWidget()
        x, y = point.x()+14, point.y()+18
        if x+self.width() > parent.width():
            x = point.x()-self.width()-14
        if y+self.height() > parent.height():
            y = point.y()-self.height()-18
        self.move(QPoint(max(0, min(x, parent.width()-self.width())),
                         max(0, min(y, parent.height()-self.height()))))
        self.raise_()
        self.show()
        # QtAgg truncates fractional-DPI partial image bounds after erasing the
        # dirty rectangle. Moving/resizing this child can therefore leave a
        # white pixel strip, including outside the axes or beside the colorbar.
        # Repaint from the current full Agg buffer, with Qt coalescing updates;
        # do not call draw/draw_idle or keep a separate (potentially stale) copy.
        parent.update()

    def hideEvent(self, event):
        super().hideEvent(event)
        # Also restore the old box on leave, zoom/pan, click and layer changes.
        self.parentWidget().update()
