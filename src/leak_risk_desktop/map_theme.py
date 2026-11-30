"""Shared object semantics; risk cloud/contour colour scales remain independent."""
from common import feature_flags as features
from common.region_types import REGION_TYPES, REGION_FILL_OPACITY, present_types, region_color, region_label
POPULATION_COLOR = '#e69500'
POPULATION_FILL = '#ffc04d50'
TARGET_COLOR = '#ba25d4'
TARGET_FILL = '#ba25d426'
OBJECT_LEGEND = '橙黄色：人居区域　紫色：敏感目标'

def qt_rgba(value):
    """Translate the shared RRGGBBAA notation (Qt expects AARRGGBB)."""
    from PySide6.QtGui import QColor
    color=QColor(value[:7]);color.setAlpha(int(value[7:9],16));return color


def add_object_legend(ax, population=True, targets=True, font=None):
    if not features.NEW_OBJECT_COLORS:return None
    from matplotlib.patches import Patch
    from matplotlib.lines import Line2D
    handles=[]
    if population:
        handles.append(Patch(facecolor=POPULATION_FILL, edgecolor=POPULATION_COLOR, label='人居区域'))
    if targets:
        handles.append(Line2D([], [], marker='D', color=TARGET_COLOR, markeredgecolor='white',
                              linestyle='--', label='敏感目标'))
    if handles:
        return ax.legend(handles=handles, loc='upper left', prop=font, framealpha=.9)


def type_combo():
    from PySide6.QtWidgets import QComboBox
    combo = QComboBox()
    select_type(combo, 'other')
    return combo


def select_type(combo, code):
    """Preserve a future code on edit until the user explicitly replaces it."""
    blocked = combo.blockSignals(True)
    combo.clear()
    for key, (name, _color) in REGION_TYPES.items():
        combo.addItem(name, key)
    if code not in REGION_TYPES:
        combo.addItem('其他（未知类型，保留原值）', code)
        combo.setToolTip(f'原区域类型：{code}。未重新选择时保留原值；重新选择将替换原值。')
    else:
        combo.setToolTip('仅用于分类及显示，不影响风险计算。')
    combo.setCurrentIndex(combo.findData(code))
    combo.blockSignals(blocked)


def type_legend():
    from PySide6.QtWidgets import QLabel
    label = QLabel()
    label.setWordWrap(True)
    label.setMaximumHeight(66)
    label.hide()
    return label


def update_type_legend(label, populations=(), targets=()):
    """Compact legend outside the plot, never over a risk field/contour."""
    from html import escape
    codes = present_types((*populations, *targets))
    label.setProperty('regionTypes', codes)
    entries = '　'.join(f'<span style="color:{REGION_TYPES[c][1]}">■</span> {escape(REGION_TYPES[c][0])}' for c in codes)
    label.setText('区域类型：' + entries + '<br>图形：半透明面为人口区域；菱形标记或虚线边界为敏感目标。' if codes else '')
    label.setToolTip('区域类型：' + '、'.join(REGION_TYPES[c][0] for c in codes))
    label.setVisible(bool(codes))


def type_fill(value):
    from PySide6.QtGui import QColor
    color = QColor(region_color(value))
    color.setAlphaF(REGION_FILL_OPACITY)
    return color
