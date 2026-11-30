"""UI adapter for Module 1 natural-gas compositions."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3

from modules.module1_basic_data.gas_composition import (
    GasCompositionRepository,
    GasCompositionService,
    gas_extension_available,
)
from modules.module1_basic_data.repositories import M1Error
from modules.module1_basic_data.contracts import parse_json
from modules.module1_basic_data.region_contracts import RegionAggregate

from .m1_region import M1UiError
from .workspace import read_only


class GasCompositionManager:
    def __init__(self, session):
        self.session = session

    @contextmanager
    def service(self, *, write: bool = False):
        document = self.session.document
        if document is None or self.session.path is None or self.session.saved is None:
            raise M1UiError("workspace_unsaved", "项目", "请先保存当前项目", "保存项目后重试。")
        if write and (read_only(self.session.path) or document != self.session.saved):
            raise M1UiError("workspace_not_writable", "项目", "当前项目尚未保存或为只读", "保存项目后重试。")
        if not document.m1_database:
            if write:
                raise M1UiError("data_missing", "基础资料", "请先在区域与地图中保存区域", "保存区域后重试。")
            yield None
            return
        database = Path(document.m1_database)
        if not database.is_file():
            raise M1UiError("data_missing", "基础资料", "当前项目基础资料缺失", "恢复原资料后重试。")
        if not write and not gas_extension_available(database):
            yield None
            return
        repository = None
        try:
            repository = GasCompositionRepository(database, readonly=not write)
            yield GasCompositionService(repository, owner_workspace_id=document.workspace_id)
        except M1Error as error:
            raise M1UiError(error.code, error.field, str(error), "检查填写内容后重试。") from error
        finally:
            if repository is not None:
                repository.close()

    def stations(self, region_id, region_version):
        with self.service() as service:
            if service is not None:
                return service.stations(region_id, region_version)

        # A newly created project has region records before it has ever saved a
        # gas composition.  Reading the already-saved wells must not require us
        # to create the additive gas tables as a side effect of merely opening
        # the page.
        document = self.session.document
        database = Path(document.m1_database)
        uri = f"file:{database.resolve().as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as db:
            row = db.execute(
                "SELECT document FROM region_aggregates WHERE id=? AND version=? AND owner=?",
                (region_id, region_version, document.workspace_id),
            ).fetchone()
        if row is None:
            raise M1UiError("region_not_found", "适用井站", "请选择当前项目中已保存的区域", "重新选择区域。")
        region = RegionAggregate.model_validate(parse_json(row[0]))
        return tuple(sorted(
            ((member.ref.record_id, member.payload()["well_name"])
             for member in region.members if member.ref.kind == "well_record"),
            key=lambda item: item[1],
        ))

    def list(self, region_id, region_version):
        with self.service() as service:
            if service is None:return ()
            records=service.list(region_id,region_version)
            current=[service.repository.current(service.owner,region_id,region_version,sid) for sid,_ in service.stations(region_id,region_version)]
            if any(current):
                keys={(r.composition_id,r.version) for r in current if r is not None}
                unbound={sid for sid,_ in service.stations(region_id,region_version) if service.repository.current(service.owner,region_id,region_version,sid) is None}
                return tuple(r for r in records if (r.composition_id,r.version) in keys or set(r.station_ids)&unbound)
            return records

    def get(self, composition_id, version):
        with self.service() as service:
            if service is None:
                raise M1UiError("composition_not_found", "天然气组成", "天然气组成不存在", "重新选择。")
            return service.get(composition_id, version)

    def current(self,region_id,region_version,station_id):
        with self.service() as service:
            return None if service is None else service.repository.current(service.owner,region_id,region_version,station_id)

    def save(self, **values):
        with self.service(write=True) as service:
            return service.save(**values)

    def reports(self, record):
        from modules.module1_basic_data.gas_report_trace import read_reports
        with self.service() as service:
            return () if service is None else read_reports(service.repository, record)

    def clean_duplicates(self):
        from uuid import uuid4
        from .gas_retention import clean_duplicates
        target=Path(self.session.path).parent/('gas-cleanup-audit-'+uuid4().hex+'.json')
        with self.service(write=True) as service:
            return clean_duplicates(service.repository,service.owner,self.session.path,target)


__all__ = ["GasCompositionManager"]
