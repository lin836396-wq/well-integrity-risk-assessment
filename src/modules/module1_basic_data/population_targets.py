"""Module 1 population-area and sensitive-target storage extension.

Geometry is stored only in region-local engineering metres.  This extension is
deliberately not connected to the frozen M1-to-M2 or M5 calculation contracts.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from math import hypot, isfinite, pi
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4
import sqlite3

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictInt, StrictStr, field_validator, model_validator, model_serializer

from .contracts import canonical, digest, parse_json
from .repositories import M1Error, SQLiteRepository
from .region_contracts import RegionAggregate


SCHEMA_VERSION = "m1_population_targets_v0.1"
M5_TARGET_CATEGORIES = (
    "高度敏感防护目标", "重要防护目标", "一般防护目标一类",
    "一般防护目标二类", "一般防护目标三类",
)
INCLUSION_LABELS = {
    "included_no_repeat": "已计入，不重复计算人数",
    "not_included_separate": "未计入，单独统计人数",
    "uncertain_confirm_later": "不确定，后续计算前确认",
}


def _real(value: Any) -> float:
    if type(value) not in (int, float):
        raise ValueError("必须输入数值")
    value = float(value)
    if not isfinite(value):
        raise ValueError("必须输入有限数值")
    return value


Real = Annotated[float, BeforeValidator(_real)]
NonNegative = Annotated[Real, Field(ge=0.0)]
Positive = Annotated[Real, Field(gt=0.0)]
NonNegativeInt = Annotated[StrictInt, Field(ge=0)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always", allow_inf_nan=False)


class LocalPoint(_StrictModel):
    x_m: NonNegative
    y_m: NonNegative


class LocalGeometry(_StrictModel):
    shape: Literal["point", "polygon", "rectangle", "circle"]
    points: tuple[LocalPoint, ...]
    radius_m: Positive | None = None

    @model_validator(mode="after")
    def valid_shape(self):
        if self.shape == "point" and (len(self.points) != 1 or self.radius_m is not None):
            raise ValueError("点目标必须且只能包含一个位置")
        if self.shape in ("polygon", "rectangle"):
            if len(self.points) < 3 or self.radius_m is not None or polygon_area(self.points) <= 0:
                raise ValueError("面范围至少需要3个有效顶点且面积必须大于0")
        if self.shape == "circle" and (len(self.points) != 1 or self.radius_m is None):
            raise ValueError("圆形范围必须包含圆心和大于0的半径")
        return self

    @property
    def area_m2(self) -> float:
        if self.shape in ("point",):
            return 0.0
        if self.shape == "circle":
            return pi * self.radius_m ** 2
        return polygon_area(self.points)


class RegionBinding(_StrictModel):
    region_id: StrictStr
    region_version: StrictInt = Field(gt=0)
    region_name: StrictStr
    east_west_m: Positive
    north_south_m: Positive


class _RegionTypedRecord(_StrictModel):
    # StrictStr deliberately accepts future codes without dropping their value.
    region_type: StrictStr = 'other'

    @model_serializer(mode='wrap')
    def preserve_legacy_document(self, handler):
        data = handler(self)
        # Old records were signed without this optional field. Reading them
        # must preserve both the canonical document and its original checksum.
        if 'region_type' not in self.model_fields_set:
            data.pop('region_type', None)
        return data


class PopulationAreaRecord(_RegionTypedRecord):
    population_id: StrictStr
    version: StrictInt = Field(gt=0)
    etag: StrictInt = Field(gt=0)
    owner_workspace_id: StrictStr
    region: RegionBinding
    name: StrictStr
    geometry: LocalGeometry
    maximum_people: NonNegativeInt
    daytime_people: NonNegativeInt | None = None
    nighttime_people: NonNegativeInt | None = None
    representative_period: StrictStr | None = None
    data_source: StrictStr | None = None
    notes: StrictStr | None = None
    created_at_utc: StrictStr
    modified_at_utc: StrictStr
    state: Literal["saved", "used"] = "saved"
    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    content_sha256: StrictStr

    @model_validator(mode="after")
    def consistent(self):
        if not self.name.strip():
            raise ValueError("请填写人口区域名称")
        if self.geometry.shape == "point" or self.geometry.area_m2 <= 0:
            raise ValueError("人口区域必须是面积大于0的范围")
        if self.daytime_people is not None and self.daytime_people > self.maximum_people:
            raise ValueError("白天人数不得超过最大同时人数")
        if self.nighttime_people is not None and self.nighttime_people > self.maximum_people:
            raise ValueError("夜间人数不得超过最大同时人数")
        _geometry_in_region(self.geometry, self.region)
        if self.content_sha256 != digest(self.model_dump(exclude={"content_sha256"})):
            raise ValueError("人口区域内容校验失败")
        return self


class SensitiveTargetRecord(_RegionTypedRecord):
    target_id: StrictStr
    version: StrictInt = Field(gt=0)
    etag: StrictInt = Field(gt=0)
    owner_workspace_id: StrictStr
    region: RegionBinding
    name: StrictStr
    geometry: LocalGeometry
    category: StrictStr
    other_category_description: StrictStr | None = None
    evaluation_height_m: NonNegative = 1.5
    capacity_people: NonNegativeInt | None = None
    population_inclusion: Literal["included_no_repeat", "not_included_separate", "uncertain_confirm_later"]
    data_source: StrictStr | None = None
    notes: StrictStr | None = None
    created_at_utc: StrictStr
    modified_at_utc: StrictStr
    state: Literal["saved", "used"] = "saved"
    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    content_sha256: StrictStr

    @model_validator(mode="after")
    def consistent(self):
        if not self.name.strip():
            raise ValueError("请填写目标名称")
        if self.geometry.shape not in ("point", "polygon", "rectangle"):
            raise ValueError("敏感目标只支持点目标或面目标")
        if self.category not in M5_TARGET_CATEGORIES + ("其他",):
            raise ValueError("请选择有效的目标类别")
        if self.category == "其他" and not (self.other_category_description or "").strip():
            raise ValueError("选择其他类别时请填写说明")
        _geometry_in_region(self.geometry, self.region)
        if self.content_sha256 != digest(self.model_dump(exclude={"content_sha256"})):
            raise ValueError("敏感目标内容校验失败")
        return self


def polygon_area(points: tuple[LocalPoint, ...]) -> float:
    return abs(sum(a.x_m * b.y_m - b.x_m * a.y_m for a, b in zip(points, points[1:] + points[:1]))) / 2.0


def _geometry_in_region(geometry: LocalGeometry, region: RegionBinding) -> None:
    if any(point.x_m > region.east_west_m or point.y_m > region.north_south_m for point in geometry.points):
        raise ValueError("图形超出当前区域底图范围")
    if geometry.shape == "circle":
        point = geometry.points[0]
        if point.x_m - geometry.radius_m < 0 or point.y_m - geometry.radius_m < 0 or point.x_m + geometry.radius_m > region.east_west_m or point.y_m + geometry.radius_m > region.north_south_m:
            raise ValueError("圆形范围超出当前区域底图")


def _record(model, **values):
    probe = model.model_construct(content_sha256="0" * 64, **values)
    values["content_sha256"] = digest(probe.model_dump(exclude={"content_sha256"}))
    return model.model_validate(values)


def _point_in_polygon(point: LocalPoint, polygon: tuple[LocalPoint, ...]) -> bool:
    inside = False
    j = len(polygon) - 1
    for i, current in enumerate(polygon):
        previous = polygon[j]
        if ((current.y_m > point.y_m) != (previous.y_m > point.y_m)):
            x = (previous.x_m - current.x_m) * (point.y_m - current.y_m) / (previous.y_m - current.y_m) + current.x_m
            if point.x_m < x:
                inside = not inside
        j = i
    return inside


def _orientation(a, b, c):
    return (b.x_m-a.x_m)*(c.y_m-a.y_m)-(b.y_m-a.y_m)*(c.x_m-a.x_m)


def _segments_intersect(a, b, c, d) -> bool:
    return ((_orientation(a,b,c) >= 0) != (_orientation(a,b,d) >= 0) and
            (_orientation(c,d,a) >= 0) != (_orientation(c,d,b) >= 0))


def _distance_segment(p, a, b) -> float:
    dx, dy = b.x_m-a.x_m, b.y_m-a.y_m
    if dx == dy == 0:
        return hypot(p.x_m-a.x_m, p.y_m-a.y_m)
    t = max(0.0, min(1.0, ((p.x_m-a.x_m)*dx+(p.y_m-a.y_m)*dy)/(dx*dx+dy*dy)))
    return hypot(p.x_m-(a.x_m+t*dx), p.y_m-(a.y_m+t*dy))


def geometries_overlap(first: LocalGeometry, second: LocalGeometry) -> bool:
    """Inclusive 2-D overlap check used only to warn about double counting."""
    if first.shape == "circle" and second.shape == "circle":
        return hypot(first.points[0].x_m-second.points[0].x_m, first.points[0].y_m-second.points[0].y_m) <= first.radius_m + second.radius_m
    if first.shape == "circle" or second.shape == "circle":
        circle, area = (first, second) if first.shape == "circle" else (second, first)
        centre, radius, polygon = circle.points[0], circle.radius_m, area.points
        return _point_in_polygon(centre, polygon) or any(_distance_segment(centre, a, b) <= radius for a,b in zip(polygon, polygon[1:]+polygon[:1]))
    a, b = first.points, second.points
    return (_point_in_polygon(a[0], b) or _point_in_polygon(b[0], a) or
            any(_segments_intersect(p1,p2,q1,q2) for p1,p2 in zip(a,a[1:]+a[:1]) for q1,q2 in zip(b,b[1:]+b[:1])))


_DDL = (
    "CREATE TABLE m1_population_target_extension(version INTEGER PRIMARY KEY CHECK(version=1))",
    "INSERT INTO m1_population_target_extension VALUES(1)",
    """CREATE TABLE m1_population_areas(owner TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,etag INTEGER NOT NULL,state TEXT NOT NULL,region_id TEXT NOT NULL,region_version INTEGER NOT NULL,document TEXT NOT NULL,sha256 TEXT NOT NULL,PRIMARY KEY(id,version))""",
    """CREATE TABLE m1_sensitive_targets(owner TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,etag INTEGER NOT NULL,state TEXT NOT NULL,region_id TEXT NOT NULL,region_version INTEGER NOT NULL,document TEXT NOT NULL,sha256 TEXT NOT NULL,PRIMARY KEY(id,version))""",
)


def extension_available(path: str | Path) -> bool:
    with sqlite3.connect(Path(path).resolve()) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='m1_population_target_extension'").fetchone())


def migrate_extension(path: str | Path) -> Path | None:
    path = Path(path).resolve(); base = SQLiteRepository(path); base.close()
    with sqlite3.connect(path, isolation_level=None) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='m1_population_target_extension'").fetchone():
            if db.execute("SELECT version FROM m1_population_target_extension").fetchall() != [(1,)]:
                raise M1Error("migration_error", "人口与敏感目标", "资料扩展版本不支持")
            return None
        backup = path.with_name(path.name + ".pre_population_" + uuid4().hex + ".sqlite")
        with sqlite3.connect(backup) as target: db.backup(target)
        db.execute("BEGIN IMMEDIATE")
        try:
            for sql in _DDL: db.execute(sql)
            for table in ("m1_population_areas", "m1_sensitive_targets"):
                for action in ("INSERT", "UPDATE", "DELETE"):
                    db.execute(f"CREATE TRIGGER guard_{table}_{action.lower()} BEFORE {action} ON {table} WHEN m1_population_write()!=1 BEGIN SELECT RAISE(ABORT,'population service required'); END")
                db.execute(f"CREATE TRIGGER {table}_used_immutable BEFORE UPDATE ON {table} WHEN OLD.state='used' AND NEW.document!=OLD.document BEGIN SELECT RAISE(ABORT,'used record immutable'); END")
            db.commit()
        except BaseException:
            db.rollback(); raise
        return backup


class PopulationTargetRepository:
    def __init__(self, path: str | Path, *, readonly=False):
        self.path = Path(path).resolve()
        if not readonly: migrate_extension(self.path)
        elif not extension_available(self.path): raise M1Error("population_extension_missing", "人口与敏感目标", "尚无已保存资料")
        self.db = sqlite3.connect(f"file:{self.path.as_posix()}?mode={'ro' if readonly else 'rw'}", uri=True, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys=ON"); self._write = 0
        self.db.create_function("m1_population_write", 0, lambda: self._write)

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

    def _get(self, table, model, owner, identity, version):
        row = self.db.execute(f"SELECT document,sha256,owner FROM {table} WHERE id=? AND version=?", (identity,version)).fetchone()
        if not row or row[2] != owner: raise M1Error("record_not_found", "人口与敏感目标", "当前项目不存在该资料")
        value = model.model_validate(parse_json(row[0]))
        if digest(value) != row[1] or value.owner_workspace_id != owner: raise M1Error("artifact_integrity_error", "人口与敏感目标", "资料内容不一致")
        return value

    def get_population(self, owner,id,version): return self._get("m1_population_areas",PopulationAreaRecord,owner,id,version)
    def get_target(self, owner,id,version): return self._get("m1_sensitive_targets",SensitiveTargetRecord,owner,id,version)
    def _list(self, table, getter, owner, region_id, region_version):
        rows=self.db.execute(f"SELECT id,MAX(version) FROM {table} WHERE owner=? AND region_id=? AND region_version=? GROUP BY id ORDER BY id",(owner,region_id,region_version)).fetchall()
        return tuple(getter(owner,i,v) for i,v in rows)
    def list_population(self,owner,rid,rv): return self._list("m1_population_areas",self.get_population,owner,rid,rv)
    def list_targets(self,owner,rid,rv): return self._list("m1_sensitive_targets",self.get_target,owner,rid,rv)

    def put(self, table, value, old=None):
        identity = value.population_id if isinstance(value,PopulationAreaRecord) else value.target_id
        with self.writing():
            if old is None:
                self.db.execute(f"INSERT INTO {table} VALUES(?,?,?,?,?,?,?,?,?)",(value.owner_workspace_id,identity,value.version,value.etag,value.state,value.region.region_id,value.region.region_version,canonical(value),digest(value)))
            else:
                if old.state=="used": raise M1Error("immutable_version","人口与敏感目标","已用于计算的资料不能原地修改")
                changed=self.db.execute(f"UPDATE {table} SET etag=?,state=?,document=?,sha256=? WHERE id=? AND version=? AND etag=?",(value.etag,value.state,canonical(value),digest(value),identity,value.version,old.etag))
                if changed.rowcount!=1: raise M1Error("version_conflict","人口与敏感目标","资料已被其他操作修改")
    def delete(self,table,old):
        if old.state=="used": raise M1Error("immutable_version","人口与敏感目标","已用于计算的资料不能删除")
        identity=old.population_id if isinstance(old,PopulationAreaRecord) else old.target_id
        with self.writing(): self.db.execute(f"DELETE FROM {table} WHERE id=? AND version=? AND etag=?",(identity,old.version,old.etag))


class PopulationTargetService:
    def __init__(self, repository: PopulationTargetRepository, *, owner_workspace_id: str): self.repository=repository; self.owner=owner_workspace_id
    def _region(self, region_id, region_version):
        row=self.repository.db.execute("SELECT document FROM region_aggregates WHERE id=? AND version=? AND owner=?",(region_id,region_version,self.owner)).fetchone()
        if not row: raise M1Error("region_mismatch","当前区域","请选择当前项目中已保存的区域")
        aggregate=RegionAggregate.model_validate(parse_json(row[0])); project=next(m for m in aggregate.members if m.ref.kind=="project_record")
        return RegionBinding(region_id=region_id,region_version=region_version,region_name=project.payload()["project_name"],east_west_m=aggregate.calibration.east_west_m,north_south_m=aggregate.calibration.north_south_m)
    def list_population(self,rid,rv): self._region(rid,rv); return self.repository.list_population(self.owner,rid,rv)
    def list_targets(self,rid,rv): self._region(rid,rv); return self.repository.list_targets(self.owner,rid,rv)
    def save_population(self,*,region_id,region_version,name,geometry,maximum_people,daytime_people=None,nighttime_people=None,representative_period=None,data_source=None,notes=None,population_id=None,version=None,expected_etag=None,region_type=None):
        region=self._region(region_id,region_version); text=lambda v: None if v is None or not v.strip() else v.strip()
        base=dict(owner_workspace_id=self.owner,region=region,name=name.strip(),geometry=geometry,maximum_people=maximum_people,daytime_people=daytime_people,nighttime_people=nighttime_people,representative_period=text(representative_period),data_source=text(data_source),notes=text(notes))
        if region_type is not None: base['region_type'] = region_type
        return self._save(PopulationAreaRecord,"m1_population_areas","population_id",population_id,version,expected_etag,base)
    def save_target(self,*,region_id,region_version,name,geometry,category,other_category_description=None,evaluation_height_m=1.5,capacity_people=None,population_inclusion,data_source=None,notes=None,target_id=None,version=None,expected_etag=None,region_type=None):
        region=self._region(region_id,region_version); text=lambda v: None if v is None or not v.strip() else v.strip()
        base=dict(owner_workspace_id=self.owner,region=region,name=name.strip(),geometry=geometry,category=category,other_category_description=text(other_category_description),evaluation_height_m=evaluation_height_m,capacity_people=capacity_people,population_inclusion=population_inclusion,data_source=text(data_source),notes=text(notes))
        if region_type is not None: base['region_type'] = region_type
        return self._save(SensitiveTargetRecord,"m1_sensitive_targets","target_id",target_id,version,expected_etag,base)
    def _save(self,model,table,idfield,identity,version,etag,base):
        now=datetime.now(timezone.utc).isoformat()
        if identity is None:
            base.setdefault('region_type', 'other')
            value=_record(model,**{idfield:uuid4().hex,"version":1,"etag":1,"state":"saved","created_at_utc":now,"modified_at_utc":now,**base}); old=None
        else:
            if version is None or etag is None: raise M1Error("input_missing","人口与敏感目标","缺少当前资料状态")
            getter=self.repository.get_population if model is PopulationAreaRecord else self.repository.get_target
            old=getter(self.owner,identity,version)
            base.setdefault('region_type', old.region_type)
            probe=_record(model,**{idfield:identity,"version":version,"etag":old.etag,"state":old.state,"created_at_utc":old.created_at_utc,"modified_at_utc":old.modified_at_utc,**base})
            if probe.model_dump(exclude={"etag","content_sha256","modified_at_utc"})==old.model_dump(exclude={"etag","content_sha256","modified_at_utc"}): return old
            if old.etag!=etag: raise M1Error("version_conflict","人口与敏感目标","资料已被其他操作修改")
            value=_record(model,**{idfield:identity,"version":version if old.state=="saved" else version+1,"etag":old.etag+1 if old.state=="saved" else 1,"state":"saved","created_at_utc":old.created_at_utc,"modified_at_utc":now,**base})
        with self.repository.transaction(): self.repository.put(table,value,old if old is not None and old.state=="saved" else None)
        return value
    def delete_population(self,id,version):
        old=self.repository.get_population(self.owner,id,version)
        with self.repository.transaction(): self.repository.delete("m1_population_areas",old)
    def delete_target(self,id,version):
        old=self.repository.get_target(self.owner,id,version)
        with self.repository.transaction(): self.repository.delete("m1_sensitive_targets",old)
    def mark_population_used(self,id,version):
        old=self.repository.get_population(self.owner,id,version)
        values=old.model_dump(exclude={"etag","state","content_sha256","modified_at_utc"})
        values.update(region=old.region,geometry=old.geometry)
        value=_record(PopulationAreaRecord,etag=old.etag+1,state="used",modified_at_utc=datetime.now(timezone.utc).isoformat(),**values)
        with self.repository.transaction(): self.repository.put("m1_population_areas",value,old)
        return value
    def mark_target_used(self,id,version):
        old=self.repository.get_target(self.owner,id,version)
        values=old.model_dump(exclude={"etag","state","content_sha256","modified_at_utc"})
        values.update(region=old.region,geometry=old.geometry)
        value=_record(SensitiveTargetRecord,etag=old.etag+1,state="used",modified_at_utc=datetime.now(timezone.utc).isoformat(),**values)
        with self.repository.transaction(): self.repository.put("m1_sensitive_targets",value,old)
        return value


__all__=["SCHEMA_VERSION","M5_TARGET_CATEGORIES","INCLUSION_LABELS","LocalPoint","LocalGeometry","RegionBinding","PopulationAreaRecord","SensitiveTargetRecord","PopulationTargetRepository","PopulationTargetService","extension_available","migrate_extension","polygon_area","geometries_overlap"]
