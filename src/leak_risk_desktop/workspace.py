"""Outer workspace references only. No physical inputs or persisted eligibility.

UTF-8, strict immutable records; replace-and-readback saves with conflict checks.
Application drafts/messages are deliberately separate from frozen module objects.
"""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from typing import Annotated, Literal
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator
from .result_index import ResultReference

Text = Annotated[str, StringConstraints(strict=True, min_length=1)]
Hash = Annotated[str, StringConstraints(strict=True, pattern=r'^[0-9a-f]{64}$')]

class WorkspaceError(ValueError):
    def __init__(self, code: str, field: str, message: str):
        self.code, self.field, self.message = code, field, message
        super().__init__(f'{code} [{field}]: {message}')

class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid', validate_default=True,
                             revalidate_instances='always', allow_inf_nan=False)
    def model_copy(self, *, update=None, deep=False):
        data=self.model_dump(mode='python');data.update(update or {})
        return type(self).model_validate(data)

class PublicationRef(Record):
    """Pinned identity, not an approval token; path optional for explicit DB ID."""
    bundle_id: Text
    project_id: Text
    project_version: Annotated[StrictInt, Field(gt=0)]
    payload_sha256: Hash
    bundle_file: Text | None = None

class ArtifactRef(Record):
    """Future outer reference; no loading or business action in P0-A."""
    artifact_id: Text
    path: Text
    version: Text
    sha256: Hash

class Workspace(Record):
    schema_version: Literal['ui_workspace_v1.0'] = 'ui_workspace_v1.0'
    workspace_id: Text
    name: Text
    m1_database: Text | None = None
    asset_root: Text | None = None
    m1_project_id: Text | None = None
    publications: tuple[PublicationRef, ...] = ()
    selected_bundle_id: Text | None = None
    scenario_refs: tuple[ArtifactRef, ...] = ()
    result_refs: tuple[ResultReference | ArtifactRef, ...] = ()

    @model_validator(mode='after')
    def references(self):
        if not self.name.strip(): raise ValueError('工作区名称不能为空白')
        for v in (self.m1_database,self.asset_root,*(r.bundle_file for r in self.publications),
                  *(r.path for r in self.scenario_refs),*(r.path for r in self.result_refs)):
            if v is not None and not Path(v).is_absolute(): raise ValueError('引用路径必须是明确的绝对路径')
        ids=[r.bundle_id for r in self.publications]
        if len(ids)!=len(set(ids)): raise ValueError('发布包ID重复')
        if self.selected_bundle_id is not None and self.selected_bundle_id not in ids: raise ValueError('选中包未登记')
        if self.publications and (self.m1_database is None or self.m1_project_id is None): raise ValueError('发布引用缺少数据库/项目绑定')
        if any(r.project_id!=self.m1_project_id for r in self.publications): raise ValueError('跨M1项目发布引用')
        for refs in (self.scenario_refs,self.result_refs):
            if len({r.artifact_id for r in refs})!=len(refs): raise ValueError('工件ID重复')
        return self

def parse_workspace(raw: bytes, path: Path | None = None) -> Workspace:
    def pairs(items):
        result={}
        for k,v in items:
            if k in result: raise ValueError(f'重复JSON字段: {k}')
            result[k]=v
        return result
    def constant(s): raise ValueError(f'非法JSON常数: {s}')
    try:
        data = json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=constant)
        if path is not None:
            from .project_paths import workspace_paths
            data = workspace_paths(data, path)
        return Workspace.model_validate(data)
    except (ValueError,UnicodeError) as e:
        raise WorkspaceError('workspace_invalid','workspace',str(e)) from e

def digest(raw: bytes) -> str: return hashlib.sha256(raw).hexdigest()

def publish_new_file(temporary: Path, destination: Path) -> None:
    """Publish without replacing a concurrent writer; caller cleans the temporary path."""
    if os.name == 'nt':
        # Windows rename is exclusive and also works on volumes without hard links.
        temporary.rename(destination)
    else:
        os.link(temporary, destination)

def read_only(path: Path) -> bool:
    s=path.stat()
    return not bool(s.st_mode & stat.S_IWRITE) or bool(getattr(s,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_READONLY)

class WorkspaceStore:
    def load(self, path: Path) -> tuple[Workspace,str]:
        try: raw=path.read_bytes()
        except OSError as e: raise WorkspaceError('workspace_missing' if isinstance(e,FileNotFoundError) else 'workspace_unreadable','path',str(e)) from e
        return parse_workspace(raw, path),digest(raw)

    def save(self, value: Workspace, path: Path, *, expected_hash: str | None) -> str:
        value=Workspace.model_validate(value.model_dump(mode='python'))
        from .project_paths import portable_workspace
        raw=(json.dumps(portable_workspace(value.model_dump(mode='json'), path), ensure_ascii=False, indent=2)+'\n').encode('utf-8')
        temp=None
        def unchanged():
            if expected_hash is None:
                if path.exists(): raise WorkspaceError('workspace_exists','path','新工作区不能覆盖已有文件；请打开或选择新文件名')
            else:
                if not path.is_file(): raise WorkspaceError('workspace_missing','path','已打开的索引文件缺失，未重建或覆盖')
                if read_only(path): raise WorkspaceError('workspace_readonly','path','索引文件只读')
                if digest(path.read_bytes())!=expected_hash: raise WorkspaceError('workspace_conflict','path','文件已被其他操作修改；请重新打开核对')
        try:
            unchanged()
            with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.workspace-',suffix='.tmp',delete=False) as f:
                temp=Path(f.name);f.write(raw);f.flush();os.fsync(f.fileno())
            if temp.read_bytes()!=raw or parse_workspace(temp.read_bytes(),path)!=value: raise WorkspaceError('workspace_readback','temporary','写入回读不一致')
            unchanged()
            if expected_hash is None:
                # Exclusive creation: cannot replace an unrelated file appearing meanwhile.
                try:
                    publish_new_file(temp, path)
                except FileExistsError as exc:
                    raise WorkspaceError('workspace_exists','path','新工作区不能覆盖已有文件；请打开或选择新文件名') from exc
            else:
                # Preserve the old index before converting absolute references.
                prior=path.read_bytes()
                if prior!=raw and any(Path(v).is_absolute() for v in (json.loads(prior).get('m1_database'),) if v):
                    backup=path.with_name(path.name+'.before-portable-'+uuid4().hex+'.bak')
                    with backup.open('xb') as stream: stream.write(prior)
                os.replace(temp,path);temp=None
            saved,h=self.load(path)
            if saved!=value or h!=digest(raw): raise WorkspaceError('workspace_readback','path','保存回读不一致，不能标记已保存')
            return h
        except OSError as e:
            raise WorkspaceError('workspace_write_failed','path',str(e)) from e
        finally:
            if temp is not None and temp.exists(): temp.unlink()  # Only our new temporary file.

@dataclass(frozen=True)
class Message:
    workspace_id: str | None
    page: int
    code: str
    text: str

class WorkspaceSession:
    """One project context; no Qt, no solver, no global trusted state."""
    def __init__(self, store: WorkspaceStore | None=None):
        self.store=store or WorkspaceStore();self.document=None;self.path=None
        self.saved=None;self.disk_hash=None;self.readonly=False;self.state='empty'
        self.messages: list[Message]=[]
    @property
    def dirty(self) -> bool: return self.document is not None and self.document!=self.saved
    def _replace(self, doc, path, saved, fingerprint, readonly):
        self.document,self.path,self.saved,self.disk_hash,self.readonly=doc,path,saved,fingerprint,readonly
        self.messages.clear();self.state='readonly' if readonly else 'saved' if saved is not None else 'unsaved'
    def create(self, name: str):
        self._replace(Workspace(workspace_id=uuid4().hex,name=name),None,None,None,False)
    def open(self, path: str | Path, *, readonly: bool=False):
        if type(readonly) is not bool: raise TypeError('readonly must be bool')
        p=Path(path).resolve();doc,h=self.store.load(p)
        self._replace(doc,p,doc,h,readonly or read_only(p))
    def revise(self, **updates):
        if self.document is None: raise WorkspaceError('no_project','workspace','请先创建或打开工作区')
        if self.readonly: raise WorkspaceError('workspace_readonly','workspace','当前工作区以只读方式打开')
        self.document=self.document.model_copy(update=updates)
        self.state='dirty' if self.dirty else 'saved'
    def discard(self):
        if self.saved is None:
            self._replace(None,None,None,None,False);self.state='empty'
        else:
            self.document=self.saved;self.state='readonly' if self.readonly else 'saved'
    def save(self, path: str | Path | None=None):
        if self.document is None: raise WorkspaceError('no_project','workspace','没有工作区')
        if self.readonly: raise WorkspaceError('workspace_readonly','workspace','只读工作区不能保存')
        target=Path(path).resolve() if path is not None else self.path
        if target is None: raise WorkspaceError('workspace_path_required','path','请选择保存路径')
        if self.path is not None and target!=self.path: raise WorkspaceError('workspace_path_mismatch','path','P0-A不执行另存覆盖；请创建独立工作区')
        try: h=self.store.save(self.document,target,expected_hash=self.disk_hash)
        except (WorkspaceError,ValueError): self.state='save_failed';raise
        self.path=target;self.disk_hash=h;self.saved=self.document;self.state='saved'
    def notify(self, page: int, code: str, text: str):
        self.messages.append(Message(None if self.document is None else self.document.workspace_id,page,code,text))
