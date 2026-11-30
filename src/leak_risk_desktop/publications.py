"""Read-only M1 consumer boundary. Eligibility is rechecked, never serialized."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from .workspace import PublicationRef, Workspace, WorkspaceError

@dataclass(frozen=True)
class Verification:
    reference: PublicationRef
    historical: bool
    quality: str
    published_at: str
    detail: str
    @property
    def formal_eligible(self) -> bool: return not self.historical and self.quality=='formal'

def verify_publication(workspace: Workspace, *, bundle_id: str | None=None,
                       bundle_file: str | None=None, reference: PublicationRef | None=None,
                       historical: bool=False) -> Verification:
    """Exactly one known ID, complete-envelope file, or pinned reference.

    No database enumeration, no schema migration, no registration/publishing.
    Calls M1 formal export gate on every normal verification. Historical mode is
    explicit and cannot grant the normal M2 entry even for formerly formal data.
    """
    if type(historical) is not bool: raise TypeError('historical must be bool')
    w=Workspace.model_validate(workspace.model_dump(mode='python'))
    if sum(x is not None for x in (bundle_id,bundle_file,reference))!=1: raise WorkspaceError('bundle_reference_required','bundle','必须明确指定一个包ID、完整包文件或已登记引用')
    if w.m1_database is None or not Path(w.m1_database).is_file(): raise WorkspaceError('m1_database_missing','m1_database','请选择存在的M1数据库；不会新建数据库')
    from modules.module1_basic_data.repositories import SQLiteRepository
    from modules.module1_basic_data.services import Module1Service
    repo=SQLiteRepository(w.m1_database,readonly=True)
    try:
        service=Module1Service(repo,asset_root=w.asset_root)
        if reference is not None:
            reference=PublicationRef.model_validate(reference.model_dump())
            bundle_id=reference.bundle_id;bundle_file=reference.bundle_file
        if bundle_file is not None:
            p=Path(bundle_file)
            if not p.is_absolute(): raise WorkspaceError('bundle_path_invalid','bundle_file','发布文件路径必须为绝对路径')
            try: value=p.read_text(encoding='utf-8')
            except OSError as e: raise WorkspaceError('bundle_file_missing','bundle_file',str(e)) from e
        else:
            if type(bundle_id) is not str or not bundle_id.strip(): raise WorkspaceError('bundle_id_required','bundle_id','请提供明确的包ID')
            value=repo.get_bundle(bundle_id)
        bundle=service.verify_bundle(value,historical_replay=historical)
        if w.m1_project_id is not None and bundle.project_id!=w.m1_project_id: raise WorkspaceError('project_mismatch','project_id','发布包不属于当前工作区绑定的M1项目')
        found=PublicationRef(bundle_id=bundle.bundle_id,project_id=bundle.project_id,project_version=bundle.project_version,
                             payload_sha256=bundle.payload_sha256,bundle_file=bundle_file)
        if reference is not None and found!=reference: raise WorkspaceError('publication_binding_mismatch','publication','发布记录与索引中的固定引用不同')
        if not historical: service.export_m2_context(bundle)  # includes source assets/quality gate, not M2 construction
        return Verification(found,historical,bundle.payload.quality_status,bundle.published_at,
                            '仅历史查阅，不可用于普通M2正式入口' if historical else '正式来源资格核验通过；不代表模型工程批准')
    finally: repo.close()
