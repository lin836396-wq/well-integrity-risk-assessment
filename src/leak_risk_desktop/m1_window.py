"""Additive Module 1 phase-1 desktop window."""
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

from .m1_page import Module1DataPage
from .m1_region import M1UiError
from .transient_window import P12BMainWindow


class M1Phase1MainWindow(P12BMainWindow):
    def __init__(self):
        super().__init__()
        old = self.stack.widget(1)
        self.stack.removeWidget(old)
        self.advanced_dialog = QDialog(self)
        self.advanced_dialog.setModal(False)
        layout = QVBoxLayout(self.advanced_dialog)
        old.setParent(self.advanced_dialog)
        layout.addWidget(old)
        self.m1_data = Module1DataPage(self, self.advanced_dialog)
        self.stack.insertWidget(1, self.m1_data)
        self.limit.setText("模块1基础资料：区块底图与井站管理已接通；天然气组成、气象及人口资料后续阶段接入。")
        self.findChild(QLabel, "SidebarFootnote").setText("模块1 UI 第一阶段\n区块底图与井站资料")
        self.refresh()

    def report(self, error):
        if isinstance(error, M1UiError):
            self.session.notify(1, error.code, f"{error.field}：{error.message}\n处理：{error.suggested_action}")
            self.refresh()
        else:
            super().report(error)

    def guard_leave(self):
        if hasattr(self, "m1_data") and self.current_page == 1 and not self.m1_data.guard():
            return False
        return super().guard_leave()

    def reset_context(self):
        super().reset_context()
        if hasattr(self, "m1_data"):
            self.m1_data.reset()

    def navigate(self, index):
        super().navigate(index)
        if index == 1 and self.current_page == 1 and hasattr(self, "m1_data"):
            self.m1_data.reload()

    def refresh(self):
        super().refresh()
        if hasattr(self, "m1_data"):
            self.status.setText("模块1 UI 第一阶段 | 区块底图和井站资料写入模块1正式仓储 | 未运行任何求解器")

    def closeEvent(self, event):
        super().closeEvent(event)
        if event.isAccepted() and hasattr(self, "advanced_dialog"):
            # This owned auxiliary window must not outlive the closed M1 UI.
            # Hidden top-level dialogs otherwise interfere with later windows.
            self.advanced_dialog.close()
            self.advanced_dialog.deleteLater()
