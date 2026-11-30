"""UI adapter for Module 1 weather material."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3

from modules.module1_basic_data.contracts import parse_json
from modules.module1_basic_data.region_contracts import RegionAggregate
from modules.module1_basic_data.repositories import M1Error
from modules.module1_basic_data.weather_data import (
    RegionBinding, WeatherRepository, WeatherService, weather_extension_available,
)

from .m1_region import M1UiError
from .workspace import read_only


class WeatherManager:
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
                raise M1UiError("data_missing", "基础资料", "请先保存至少一个区域", "保存区域后重试。")
            yield None
            return
        database = Path(document.m1_database)
        if not database.is_file():
            raise M1UiError("data_missing", "基础资料", "当前项目基础资料缺失", "恢复原资料后重试。")
        if not write and not weather_extension_available(database):
            yield None
            return
        repository = None
        try:
            repository = WeatherRepository(database, readonly=not write)
            yield WeatherService(repository, owner_workspace_id=document.workspace_id)
        except M1Error as error:
            raise M1UiError(error.code, error.field, str(error), "检查填写内容后重试。") from error
        finally:
            if repository is not None:
                repository.close()

    def regions(self):
        with self.service() as service:
            if service is not None:
                return service.regions()
        document = self.session.document
        if document is None or not document.m1_database:
            return ()
        database = Path(document.m1_database)
        if not database.is_file():
            return ()
        uri = f"file:{database.resolve().as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as db:
            rows = db.execute(
                "SELECT id,MAX(version) FROM region_aggregates WHERE owner=? GROUP BY id ORDER BY id",
                (document.workspace_id,),
            ).fetchall()
            result = []
            for region_id, version in rows:
                raw = db.execute(
                    "SELECT document FROM region_aggregates WHERE id=? AND version=? AND owner=?",
                    (region_id, version, document.workspace_id),
                ).fetchone()
                aggregate = RegionAggregate.model_validate(parse_json(raw[0]))
                project = next(member for member in aggregate.members if member.ref.kind == "project_record")
                result.append(RegionBinding(
                    region_id=region_id, region_version=version,
                    region_name=project.payload()["project_name"],
                ))
        return tuple(sorted(result, key=lambda item: item.region_name))

    def list(self):
        with self.service() as service:
            return () if service is None else service.list()

    def get(self, weather_id, version):
        with self.service() as service:
            if service is None:
                raise M1UiError("weather_not_found", "气象与风况", "气象资料不存在", "重新选择。")
            return service.get(weather_id, version)

    def current_for_region(self, region_id, region_version):
        with self.service() as service:
            if service is None:
                return None, "missing"
            return service.current_for_region(region_id, region_version)

    def set_current_for_region(self, region_id, region_version, weather_id, weather_version):
        with self.service(write=True) as service:
            return service.set_current_for_region(
                region_id, region_version, weather_id, weather_version
            )

    def save(self, **values):
        with self.service(write=True) as service:
            saved = service.save(**values)
            service.adopt_saved_if_unambiguous(saved)
            return saved


__all__ = ["WeatherManager"]
