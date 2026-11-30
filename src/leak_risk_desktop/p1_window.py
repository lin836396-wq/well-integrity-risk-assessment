"""Additive P1-1 window: the frozen P0 implementation remains byte-identical."""
from .window import MainWindow
from .scenario_page import ScenarioPage,ScenarioFieldError
from PySide6.QtWidgets import QScrollArea,QLabel,QPushButton

class P1MainWindow(MainWindow):
    def __init__(self):
        super().__init__()
        old=self.stack.widget(2)
        retired=old.findChildren(QPushButton)
        self.disabled_actions=[b for b in self.disabled_actions if b not in retired]
        self.stack.removeWidget(old);old.deleteLater()
        self.scenarios=ScenarioPage(self)
        self.scenario_scroll=QScrollArea();self.scenario_scroll.setWidgetResizable(True)
        self.scenario_scroll.setWidget(self.scenarios);self.stack.insertWidget(2,self.scenario_scroll)
        self.limit.setText('P1-1：场景编辑、校验与快照；已有结果只读。计算、发布及导出均未接通。')
        self.findChild(QLabel,'SidebarFootnote').setText('P1-1 · 三模型场景表单\n不运行模型、不发布、不导出')
        self.refresh()

    def refresh(self):
        super().refresh()
        if hasattr(self,'scenarios'):
            self.status.setText('P1-1 | 模块2场景仅供模块3 | 当前未接通任何运行入口')
            if self.scenarios.dirty:self.save_badge.setText(self.save_badge.text()+' · 场景未保存')

    def report(self,error):
        if isinstance(error,ScenarioFieldError):
            self.session.notify(self.current_page,error.code,f'{error.field}: {error.message}\n处理：{error.suggested_action}')
            self.refresh()
        else:super().report(error)

    def guard_leave(self):
        page=getattr(self,'scenarios',None)
        if page is not None and not page.guard():return False
        return super().guard_leave()

    def reset_context(self):
        super().reset_context()
        if hasattr(self,'scenarios'):self.scenarios.reset()

    def navigate(self,index):
        super().navigate(index)
        if self.current_page==2:self.scenarios.reload_history()
