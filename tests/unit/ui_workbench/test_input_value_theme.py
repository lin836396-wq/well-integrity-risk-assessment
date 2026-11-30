from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDateTimeEdit, QDoubleSpinBox, QLineEdit,
    QPlainTextEdit, QStyleOptionViewItem, QTableWidget, QTableWidgetItem,
    QTextEdit,
)

from leak_risk_desktop.visual_theme import (
    InputValueItemDelegate, apply_application_theme, theme_colors,
)


def _app():
    return QApplication.instance() or QApplication([])


def _polish(widget):
    widget.show(); widget.ensurePolished(); _app().processEvents()
    return widget


def _text_colour(widget, group=QPalette.ColorGroup.Active):
    return widget.palette().color(group, QPalette.ColorRole.Text).name().lower()


def test_input_value_colours_and_popup_candidates_follow_both_themes():
    app = _app()
    for theme in ("light", "dark"):
        apply_application_theme(theme)
        expected = theme_colors(theme)
        widgets = [
            QLineEdit("12.5"), QPlainTextEdit("text"), QTextEdit("text"),
            QDoubleSpinBox(), QDateTimeEdit(),
        ]
        combo = QComboBox(); combo.addItems(["当前值", "候选值"]); widgets.append(combo)
        for widget in widgets:
            _polish(widget)
            assert _text_colour(widget) == expected["input_value"].lower()
            assert widget.font().weight() == 500
        combo.view().ensurePolished()
        assert _text_colour(combo.view()) == expected["text"].lower()
        for widget in widgets:
            widget.deleteLater()
        app.processEvents()


def test_placeholder_readonly_disabled_warning_and_error_priorities():
    app = _app(); apply_application_theme("light"); colours = theme_colors("light")
    placeholder = _polish(QLineEdit()); placeholder.setPlaceholderText("请输入")
    placeholder.style().unpolish(placeholder); placeholder.style().polish(placeholder)
    assert placeholder.palette().color(QPalette.ColorRole.PlaceholderText).name().lower() == colours["muted"].lower()

    readonly = QLineEdit("auto"); readonly.setReadOnly(True); _polish(readonly)
    assert _text_colour(readonly) == colours["input_readonly"].lower()
    assert readonly.font().weight() == 400

    disabled = QLineEdit("disabled"); disabled.setDisabled(True); _polish(disabled)
    assert _text_colour(disabled, QPalette.ColorGroup.Disabled) == colours["input_disabled"].lower()

    warning = QLineEdit("warning"); warning.setProperty("inputWarning", True); _polish(warning)
    assert _text_colour(warning) == colours["input_warning"].lower()

    failed = QLineEdit("invalid")
    failed.setProperty("inputWarning", True); failed.setProperty("inputError", True); _polish(failed)
    assert _text_colour(failed) == colours["input_error"].lower()
    for widget in (placeholder, readonly, disabled, warning, failed):
        widget.deleteLater()
    app.processEvents()


def test_only_editable_table_cells_receive_input_value_colour():
    app = _app(); apply_application_theme("dark"); colours = theme_colors("dark")
    table = QTableWidget(1, 3)
    editable = QTableWidgetItem("12.5")
    result = QTableWidgetItem("result"); result.setFlags(result.flags() & ~Qt.ItemFlag.ItemIsEditable)
    explicit_error = QTableWidgetItem("bad"); explicit_error.setForeground(QColor("#F87171"))
    table.setItem(0, 0, editable); table.setItem(0, 1, result); table.setItem(0, 2, explicit_error)
    _polish(table)
    delegate = table.itemDelegate()
    assert isinstance(delegate, InputValueItemDelegate)

    def option(column):
        value = QStyleOptionViewItem()
        delegate.initStyleOption(value, table.model().index(0, column))
        return value

    assert option(0).palette.color(QPalette.ColorRole.Text).name().lower() == colours["input_value"].lower()
    assert option(0).font.weight() == 500
    assert option(1).palette.color(QPalette.ColorRole.Text).name().lower() == colours["text"].lower()
    assert option(2).palette.color(QPalette.ColorRole.Text).name().lower() == "#f87171"
    table.deleteLater(); app.processEvents()


def test_theme_switch_preserves_control_geometry_values_and_selection():
    from PySide6.QtWidgets import QWidget, QVBoxLayout, QPushButton, QCheckBox, QTabWidget
    from PySide6.QtTest import QTest
    app = _app(); apply_application_theme('light')
    root = QWidget(); layout = QVBoxLayout(root)
    edit = QDoubleSpinBox(); edit.setRange(-100,100); edit.setSingleStep(.25); edit.setValue(12.5)
    combo = QComboBox(); combo.addItems(['已保存结果','历史结果']); combo.setCurrentIndex(1)
    check = QCheckBox('参与显示'); check.setChecked(True)
    button = QPushButton('叠加计算'); button.setProperty('role','primary')
    disabled = QPushButton('禁用操作'); disabled.setEnabled(False)
    tabs = QTabWidget(); tabs.addTab(QWidget(),'个人风险'); tabs.addTab(QWidget(),'社会风险'); tabs.setCurrentIndex(1)
    table = QTableWidget(2,2); table.setItem(0,0,QTableWidgetItem('原始数据'))
    table.setColumnWidth(0,137); table.setRowHeight(0,41); table.setCurrentCell(0,0)
    widgets = [edit,combo,check,button,disabled,tabs,table]
    for widget in widgets:layout.addWidget(widget)
    root.resize(600,650);root.show();app.processEvents()
    # Keep focus outside inputs: the existing two-pixel focus border has its
    # own queued size-hint update, unrelated to a colour theme change.
    root.setFocusPolicy(Qt.FocusPolicy.StrongFocus);root.setFocus()
    QTest.qWait(20);app.processEvents()
    def state():
        return ([widget.geometry().getRect() for widget in widgets], edit.value(),edit.minimum(),edit.maximum(),
            edit.singleStep(),combo.currentIndex(),check.isChecked(),tabs.currentIndex(),
            table.currentRow(),table.currentColumn(),table.columnWidth(0),table.rowHeight(0),
            table.item(0,0).text(),disabled.isEnabled())
    before=state(); clicked=[]; button.clicked.connect(lambda:clicked.append(True))
    try:
        for theme in ('dark','light'):
            apply_application_theme(theme);app.processEvents()
            assert state()==before
            assert '@' not in app.styleSheet()
        QTest.mouseClick(button,Qt.MouseButton.LeftButton)
        assert clicked==[True]
        QTest.mouseClick(check,Qt.MouseButton.LeftButton, pos=QPoint(8,check.height()//2))
        assert not check.isChecked()
    finally:
        root.close();root.deleteLater();app.processEvents()


def test_theme_only_changes_figure_chrome_not_engineering_data_or_colours():
    import numpy as np
    from matplotlib.figure import Figure
    from leak_risk_desktop.visual_theme import style_matplotlib_figure
    figure=Figure();ax=figure.subplots()
    field=np.array([[1e-6,2e-6],[3e-6,4e-6]])
    cloud=ax.imshow(field,cmap='jet',vmin=1e-7,vmax=1e-5)
    line,=ax.plot([1,20,44],[1e-5,5e-6,2e-7],color='#F45B69',label='F–N')
    ax.legend();ax.set_xlim(0,45);ax.set_ylim(0,2e-5)
    before=(cloud.cmap.name,cloud.get_clim(),line.get_color(),ax.get_xlim(),ax.get_ylim(),ax.get_position().bounds)
    for theme in ('dark','light'):
        style_matplotlib_figure(figure,theme)
        assert (cloud.cmap.name,cloud.get_clim(),line.get_color(),ax.get_xlim(),ax.get_ylim(),ax.get_position().bounds)==before
        np.testing.assert_array_equal(cloud.get_array(),field)
        np.testing.assert_array_equal(line.get_ydata(),[1e-5,5e-6,2e-7])
