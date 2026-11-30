"""Bounded source-read and coverage work off the Qt UI thread."""
from PySide6.QtCore import QThread,Signal
from .risk_workspace import build_request
from modules.module5_risk.v14 import validate_risk_inputs_v14

class RiskPreparation(QThread):
    progress=Signal(str,int)
    ready=Signal(object,object)
    failed=Signal(str)
    def __init__(self,args):
        super().__init__();self.args=args
    def run(self):
        try:
            self.progress.emit('正在读取已选后果与准备风险输入',0)
            q=build_request(*self.args,progress=self.progress.emit,cancel=self.isInterruptionRequested)
            issues=validate_risk_inputs_v14(q)
            if issues:raise ValueError('风险输入待完善：'+'；'.join(i.message for i in issues))
            from modules.module5_risk.coverage_diagnostics import coverage_report
            report=coverage_report(q,cancel=self.isInterruptionRequested,
                progress=lambda done,total:self.progress.emit('正在核对后果覆盖（本阶段）',int(done*100/max(1,total))))
            missing=[r['message'] for r in report['scenarios']]
            if self.isInterruptionRequested():raise InterruptedError('检查已取消')
            self.ready.emit(q,missing)
        except Exception as exc:self.failed.emit(str(exc))
