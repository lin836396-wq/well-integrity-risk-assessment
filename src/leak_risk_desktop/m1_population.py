"""UI adapter for Module 1 population areas and sensitive targets."""
from contextlib import contextmanager
from pathlib import Path

from modules.module1_basic_data.population_targets import (
    PopulationTargetRepository, PopulationTargetService, extension_available,
)
from modules.module1_basic_data.repositories import M1Error
from .m1_region import M1UiError
from .workspace import read_only


class PopulationTargetManager:
    def __init__(self, session): self.session=session

    @contextmanager
    def service(self, *, write=False):
        document=self.session.document
        if document is None or self.session.path is None or self.session.saved is None:
            raise M1UiError("workspace_unsaved","项目","请先保存当前项目","保存项目后重试。")
        if write and (read_only(self.session.path) or document != self.session.saved):
            raise M1UiError("workspace_not_writable","项目","当前项目尚未保存或为只读","保存项目后重试。")
        if not document.m1_database:
            if write: raise M1UiError("data_missing","当前区域","请先在“区域与地图”中保存区域","保存区域后重试。")
            yield None; return
        database=Path(document.m1_database)
        if not database.is_file(): raise M1UiError("data_missing","基础资料","当前项目基础资料缺失","恢复原资料后重试。")
        if not write and not extension_available(database): yield None; return
        repository=None
        try:
            repository=PopulationTargetRepository(database,readonly=not write)
            yield PopulationTargetService(repository,owner_workspace_id=document.workspace_id)
        except M1Error as error:
            raise M1UiError(error.code,error.field,str(error),"检查当前区域和填写内容后重试。") from error
        finally:
            if repository is not None: repository.close()

    def list_population(self,rid,rv):
        with self.service() as service: return () if service is None else service.list_population(rid,rv)
    def list_targets(self,rid,rv):
        with self.service() as service: return () if service is None else service.list_targets(rid,rv)
    def save_population(self,**values):
        with self.service(write=True) as service: return service.save_population(**values)
    def save_target(self,**values):
        with self.service(write=True) as service: return service.save_target(**values)
    def delete_population(self,*identity):
        with self.service(write=True) as service: service.delete_population(*identity)
    def delete_target(self,*identity):
        with self.service(write=True) as service: service.delete_target(*identity)


__all__=["PopulationTargetManager"]
