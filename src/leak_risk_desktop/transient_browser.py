"""P1-2B v0.1.1 integrity gate around the frozen metadata-only P0-B browser."""
from pathlib import Path
from PySide6.QtWidgets import QTableWidgetItem
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from .result_browser import ResultBrowser
from .result_index import ResultReference, Inspection, inspect_reference
from .scenario_workspace import loads
from .workspace import ArtifactRef, WorkspaceError, digest
from .transient_run import TransientRunService
from .transient_integrity import validate_native_collection


def inspect_transient_reference(session, ref, services=None):
    """No writes. Historical task state stays on disk, invalid data stays blocked."""
    original=inspect_reference(session.document,ref)
    if ref.kind!='m3_dynamic':
        return original
    try:
        if original.code!='loader_missing':
            raise ValueError(original.code+': '+'; '.join(original.reasons))
        services={} if services is None else services
        if session.path is not None:
            if session.path not in services:services[session.path]=TransientRunService(session.path)
            service=services[session.path]
            if Path(ref.path).resolve().parent.parent==service.root:
                receipt_path=service.root/('task-'+ref.application_task_id+'.json')
                if receipt_path.parent!=service.root:
                    raise ValueError('任务引用路径越界')
                receipt=ArtifactRef.model_validate_json(receipt_path.read_bytes())
                state=service.read(receipt)
                if state.status!='succeeded' or state.result_reference!=ref:
                    raise ValueError('任务未成功或结果引用与历史任务不一致')
                return original
        # Explicit external collections also require structural validation;
        # summary-only historical references remain metadata, never full results.
        raw=Path(ref.path).read_bytes();inp=Path(ref.input_file.path).read_bytes()
        if digest(raw)!=ref.sha256 or digest(inp)!=ref.input_file.sha256:
            raise ValueError('工件或输入指纹变化')
        value=loads(raw.decode('utf-8'))
        if set(value)=={'frames','receptor_time_series','summary'}:
            validate_native_collection(GaussianTransientPlumeInputSnapshot.model_validate(loads(inp.decode('utf-8'))),raw)
        return original
    except (ValueError,TypeError,OSError,ArithmeticError,KeyError) as exc:
        return Inspection('unavailable','result_integrity_failed',
            ('完整性检查未通过／不可查看；历史任务记录保留，不认可当前工件。'+str(exc),),
            original.identity,original_status='历史状态不变；当前工件未通过',
            quality=original.quality,origin=original.origin)


class TransientResultBrowser(ResultBrowser):
    """Only P1-2B uses this subclass; P0 and P1-2A keep frozen behavior."""
    def __init__(self,*args,**kwargs):
        self._dynamic_services={}
        super().__init__(*args,**kwargs)

    def reload(self,*args):
        super().reload(*args)
        for index,(ref,old) in enumerate(self.rows):
            if isinstance(ref,ResultReference) and ref.kind=='m3_dynamic':
                check=inspect_transient_reference(self.session,ref,self._dynamic_services)
                self.rows[index]=(ref,check)
                if check.code=='result_integrity_failed':
                    for column,text in ((2,'完整性未通过／不可查看'),(4,check.code+'：'+'；'.join(check.reasons))):
                        item=QTableWidgetItem(text);item.setToolTip(text);self.table.setItem(index,column,item)

    def open_selected(self):
        index=self.table.currentRow()
        if 0<=index<len(self.rows):
            ref,_=self.rows[index]
            if isinstance(ref,ResultReference) and ref.kind=='m3_dynamic':
                check=inspect_transient_reference(self.session,ref,self._dynamic_services)
                if check.code=='result_integrity_failed':
                    self.report(WorkspaceError(check.code,'result','；'.join(check.reasons)))
                    self.reload()
                    return
        super().open_selected()
