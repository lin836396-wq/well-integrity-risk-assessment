"""Versioned Module-1 monitoring points in region-local engineering metres."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4
import sqlite3

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictInt, StrictStr, model_validator

from .contracts import canonical, digest, parse_json
from .population_targets import RegionBinding
from .region_contracts import RegionAggregate
from .repositories import M1Error, SQLiteRepository


SCHEMA_VERSION = "m1_monitor_points_v0.1"


def _real(value: Any) -> float:
    if type(value) not in (int, float):
        raise ValueError("必须输入数值")
    result = float(value)
    if not isfinite(result):
        raise ValueError("必须输入有限数值")
    return result


Real = Annotated[float, BeforeValidator(_real)]
NonNegative = Annotated[Real, Field(ge=0.0)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always", allow_inf_nan=False)


class MonitorPointRecord(_StrictModel):
    point_id: StrictStr
    version: StrictInt = Field(gt=0)
    etag: StrictInt = Field(gt=0)
    owner_workspace_id: StrictStr
    region: RegionBinding
    name: StrictStr
    x_m: NonNegative
    y_m: NonNegative
    height_m: NonNegative = 1.5
    state: Literal["saved", "used"] = "saved"
    created_at_utc: StrictStr
    modified_at_utc: StrictStr
    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    content_sha256: StrictStr

    @model_validator(mode="after")
    def consistent(self):
        if not self.name.strip():
            raise ValueError("请填写监测点名称")
        if self.x_m > self.region.east_west_m or self.y_m > self.region.north_south_m:
            raise ValueError("监测点超出当前区域底图范围")
        if self.content_sha256 != digest(self.model_dump(exclude={"content_sha256"})):
            raise ValueError("监测点内容校验失败")
        return self


def _record(**values) -> MonitorPointRecord:
    # Hash the same canonical numeric representation that strict validation
    # stores; service callers may legitimately pass integer metre values.
    for key in ("x_m", "y_m", "height_m"):
        values[key] = float(values[key])
    probe = MonitorPointRecord.model_construct(content_sha256="0" * 64, **values)
    values["content_sha256"] = digest(probe.model_dump(exclude={"content_sha256"}))
    return MonitorPointRecord.model_validate(values)


def extension_available(path: str | Path) -> bool:
    with sqlite3.connect(Path(path).resolve()) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='m1_monitor_point_extension'").fetchone())


def migrate_extension(path: str | Path) -> Path | None:
    path = Path(path).resolve(); base = SQLiteRepository(path); base.close()
    with sqlite3.connect(path, isolation_level=None) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='m1_monitor_point_extension'").fetchone():
            if db.execute("SELECT version FROM m1_monitor_point_extension").fetchall() != [(1,)]:
                raise M1Error("migration_error", "监测点", "监测点资料扩展版本不支持")
            return None
        backup = path.with_name(path.name + ".pre_monitor_points_" + uuid4().hex + ".sqlite")
        with sqlite3.connect(backup) as target: db.backup(target)
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("CREATE TABLE m1_monitor_point_extension(version INTEGER PRIMARY KEY CHECK(version=1))")
            db.execute("INSERT INTO m1_monitor_point_extension VALUES(1)")
            db.execute("""CREATE TABLE m1_monitor_points(owner TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,etag INTEGER NOT NULL,state TEXT NOT NULL,region_id TEXT NOT NULL,region_version INTEGER NOT NULL,document TEXT NOT NULL,sha256 TEXT NOT NULL,PRIMARY KEY(id,version))""")
            for action in ("INSERT", "UPDATE", "DELETE"):
                db.execute(f"CREATE TRIGGER guard_m1_monitor_points_{action.lower()} BEFORE {action} ON m1_monitor_points WHEN m1_monitor_write()!=1 BEGIN SELECT RAISE(ABORT,'monitor point service required'); END")
            db.execute("CREATE TRIGGER m1_monitor_points_used_immutable BEFORE UPDATE ON m1_monitor_points WHEN OLD.state='used' AND NEW.document!=OLD.document BEGIN SELECT RAISE(ABORT,'used record immutable'); END")
            db.commit()
        except BaseException:
            db.rollback(); raise
        return backup


class MonitorPointRepository:
    def __init__(self, path: str | Path, *, readonly=False):
        self.path = Path(path).resolve()
        if not readonly: migrate_extension(self.path)
        elif not extension_available(self.path): raise M1Error("monitor_extension_missing", "监测点", "尚无已保存监测点")
        self.db = sqlite3.connect(f"file:{self.path.as_posix()}?mode={'ro' if readonly else 'rw'}", uri=True, isolation_level=None, check_same_thread=False)
        self._write = 0; self.db.create_function("m1_monitor_write", 0, lambda: self._write)

    def close(self): self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try: yield
        except BaseException: self.db.rollback(); raise
        else: self.db.commit()

    @contextmanager
    def writing(self):
        self._write += 1
        try: yield
        finally: self._write -= 1

    def get(self, owner, point_id, version):
        row = self.db.execute("SELECT document,sha256,owner FROM m1_monitor_points WHERE id=? AND version=?", (point_id, version)).fetchone()
        if not row or row[2] != owner: raise M1Error("record_not_found", "监测点", "当前项目不存在该监测点")
        value = MonitorPointRecord.model_validate(parse_json(row[0]))
        if digest(value) != row[1] or value.owner_workspace_id != owner: raise M1Error("artifact_integrity_error", "监测点", "监测点内容不一致")
        return value

    def list(self, owner, region_id, region_version):
        rows = self.db.execute("SELECT id,MAX(version) FROM m1_monitor_points WHERE owner=? AND region_id=? AND region_version=? GROUP BY id ORDER BY id", (owner, region_id, region_version)).fetchall()
        return tuple(self.get(owner, identity, version) for identity, version in rows)

    def put(self, value):
        with self.writing():
            self.db.execute("INSERT INTO m1_monitor_points VALUES(?,?,?,?,?,?,?,?,?)", (value.owner_workspace_id, value.point_id, value.version, value.etag, value.state, value.region.region_id, value.region.region_version, canonical(value), digest(value)))

    def delete(self, value):
        if value.state == "used": raise M1Error("immutable_version", "监测点", "已用于计算的监测点版本不能删除")
        latest = self.db.execute(
            "SELECT version,etag FROM m1_monitor_points WHERE owner=? AND id=? ORDER BY version DESC LIMIT 1",
            (value.owner_workspace_id, value.point_id),
        ).fetchone()
        if latest != (value.version, value.etag):
            raise M1Error("version_conflict", "监测点", "监测点已发生变化，请重新读取")
        used = self.db.execute(
            "SELECT 1 FROM m1_monitor_points WHERE owner=? AND id=? AND state='used' LIMIT 1",
            (value.owner_workspace_id, value.point_id),
        ).fetchone()
        if used:
            raise M1Error("immutable_version", "监测点", "已用于计算的监测点版本不能删除")
        with self.writing():
            changed = self.db.execute(
                "DELETE FROM m1_monitor_points WHERE owner=? AND id=?",
                (value.owner_workspace_id, value.point_id),
            )
            if changed.rowcount < 1: raise M1Error("version_conflict", "监测点", "监测点已发生变化，请重新读取")


class MonitorPointService:
    def __init__(self, repository: MonitorPointRepository, *, owner_workspace_id: str):
        self.repository = repository; self.owner = owner_workspace_id

    def _region(self, region_id, region_version):
        row = self.repository.db.execute("SELECT document FROM region_aggregates WHERE id=? AND version=? AND owner=?", (region_id, region_version, self.owner)).fetchone()
        if not row: raise M1Error("region_mismatch", "当前区域", "请选择当前项目中已保存的区域")
        aggregate = RegionAggregate.model_validate(parse_json(row[0]))
        return RegionBinding(region_id=region_id, region_version=region_version, region_name=aggregate.calibration.region_name, east_west_m=aggregate.calibration.east_west_m, north_south_m=aggregate.calibration.north_south_m)

    def list(self, region_id, region_version):
        self._region(region_id, region_version)
        return self.repository.list(self.owner, region_id, region_version)

    def save(self, *, region_id, region_version, name, x_m, y_m, height_m=1.5, point_id=None, version=None, expected_etag=None):
        region = self._region(region_id, region_version); now = datetime.now(timezone.utc).isoformat()
        if point_id is None:
            values = dict(point_id=uuid4().hex, version=1, etag=1, created_at_utc=now)
        else:
            if version is None or expected_etag is None: raise M1Error("input_missing", "监测点", "缺少当前监测点版本")
            old = self.repository.get(self.owner, point_id, version)
            if old.etag != expected_etag: raise M1Error("version_conflict", "监测点", "监测点已发生变化，请重新读取")
            values = dict(point_id=point_id, version=old.version + 1, etag=1, created_at_utc=old.created_at_utc)
        value = _record(owner_workspace_id=self.owner, region=region, name=name.strip(), x_m=x_m, y_m=y_m, height_m=height_m, state="saved", modified_at_utc=now, **values)
        with self.repository.transaction(): self.repository.put(value)
        return value

    def delete(self, point_id, version):
        value = self.repository.get(self.owner, point_id, version)
        with self.repository.transaction(): self.repository.delete(value)


__all__ = ["MonitorPointRecord", "MonitorPointRepository", "MonitorPointService", "extension_available", "migrate_extension"]
