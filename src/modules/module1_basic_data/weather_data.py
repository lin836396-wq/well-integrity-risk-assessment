"""Module 1 weather and joint wind-condition storage extension.

The extension is intentionally separate from the frozen M1-to-M2 contract.
It stores user-entered weather material, exact region bindings and joint wind
conditions in the existing project SQLite database for later approved use.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4
import math
import sqlite3

from pydantic import (
    BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StrictInt,
    StrictStr, field_validator, model_validator,
)

from .contracts import canonical, digest, parse_json
from .repositories import M1Error, SQLiteRepository
from .region_contracts import RegionAggregate


WEATHER_SCHEMA_VERSION = "m1_weather_data_v0.1"
COMPASS_16 = (
    ("N", 0.0, "北风"), ("NNE", 22.5, "北东北风"),
    ("NE", 45.0, "东北风"), ("ENE", 67.5, "东东北风"),
    ("E", 90.0, "东风"), ("ESE", 112.5, "东东南风"),
    ("SE", 135.0, "东南风"), ("SSE", 157.5, "南东南风"),
    ("S", 180.0, "南风"), ("SSW", 202.5, "南西南风"),
    ("SW", 225.0, "西南风"), ("WSW", 247.5, "西西南风"),
    ("W", 270.0, "西风"), ("WNW", 292.5, "西西北风"),
    ("NW", 315.0, "西北风"), ("NNW", 337.5, "北西北风"),
)
STABILITIES = ("A", "B", "C", "D", "E", "F")


def _real(value: Any) -> float:
    if type(value) not in (int, float):
        raise ValueError("必须输入数值")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("必须输入有限数值")
    return result


Real = Annotated[float, BeforeValidator(_real)]
Positive = Annotated[Real, Field(gt=0.0)]
NonNegative = Annotated[Real, Field(ge=0.0)]
Angle = Annotated[Real, Field(ge=0.0, lt=360.0)]
Percent = Annotated[Real, Field(ge=0.0, le=100.0)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always", allow_inf_nan=False)


class RegionBinding(_StrictModel):
    region_id: StrictStr
    region_version: StrictInt = Field(gt=0)
    region_name: StrictStr


class RepresentativeWind(_StrictModel):
    direction_code: StrictStr
    direction_deg: Angle
    representative_speed_m_s: NonNegative
    stability_class: Literal["A", "B", "C", "D", "E", "F"]
    calm_or_low_wind: StrictBool = False
    condition_note: StrictStr | None = None

    @field_validator("direction_code")
    @classmethod
    def direction_is_known(cls, value):
        if value not in {item[0] for item in COMPASS_16}:
            raise ValueError("来风方向必须为16方位之一")
        return value


class JointWindCondition(_StrictModel):
    direction_label: StrictStr | None = None
    direction_deg: Angle | None = None
    speed_lower_m_s: NonNegative
    speed_upper_m_s: NonNegative
    representative_speed_m_s: NonNegative
    stability_class: Literal["A", "B", "C", "D", "E", "F"] | None = None
    frequency_percent: Percent
    calm: StrictBool = False
    notes: StrictStr | None = None

    @model_validator(mode="after")
    def consistent(self):
        if self.speed_upper_m_s < self.speed_lower_m_s:
            raise ValueError("风速上限不得小于下限")
        if not self.speed_lower_m_s <= self.representative_speed_m_s <= self.speed_upper_m_s:
            raise ValueError("代表风速必须位于上下限之间")
        if not self.calm and (self.direction_deg is None or not (self.direction_label or "").strip()):
            raise ValueError("非静风行必须填写来风方向和角度")
        return self

    @property
    def display_name(self) -> str:
        compass_names = {code: name for code, _angle, name in COMPASS_16}
        direction = "静风" if self.calm else compass_names.get(self.direction_label or "", self.direction_label or f"{self.direction_deg:g}°")
        return f"{direction}｜{self.representative_speed_m_s:g} m/s｜稳定度{self.stability_class or '沿用场景'}｜发生频率{self.frequency_percent:g}%"


class WeatherRecord(_StrictModel):
    weather_id: StrictStr
    version: StrictInt = Field(gt=0)
    etag: StrictInt = Field(gt=0)
    owner_workspace_id: StrictStr
    name: StrictStr
    measurement_height_m: Positive
    ambient_temperature_c: Real
    ambient_absolute_pressure_kpa: Positive
    regions: tuple[RegionBinding, ...] = Field(min_length=1)
    mode: Literal["representative", "wind_rose"]
    representative_wind: RepresentativeWind | None = None
    wind_rose_rows: tuple[JointWindCondition, ...] = ()
    station_name: StrictStr | None = None
    station_location: StrictStr | None = None
    statistics_start_date: StrictStr | None = None
    statistics_end_date: StrictStr | None = None
    data_source: StrictStr | None = None
    notes: StrictStr | None = None
    state: Literal["saved", "used"] = "saved"
    schema_version: Literal[WEATHER_SCHEMA_VERSION] = WEATHER_SCHEMA_VERSION
    content_sha256: StrictStr

    @field_validator("regions")
    @classmethod
    def unique_regions(cls, value):
        identities = {(item.region_id, item.region_version) for item in value}
        if len(identities) != len(value):
            raise ValueError("适用区域选择重复")
        return tuple(value)

    @model_validator(mode="after")
    def consistent(self):
        if not self.name.strip():
            raise ValueError("请填写气象资料名称")
        if self.mode == "representative":
            if self.representative_wind is None or self.wind_rose_rows:
                raise ValueError("代表风况资料内容不完整")
        else:
            if self.representative_wind is not None or not self.wind_rose_rows:
                raise ValueError("风玫瑰联合风况不能为空")
            total = math.fsum(item.frequency_percent for item in self.wind_rose_rows)
            if not 99.5 <= total <= 100.5:
                raise ValueError("发生频率合计应接近100%，请检查数据")
        expected = digest(self.model_dump(exclude={"content_sha256"}))
        if self.content_sha256 != expected:
            raise ValueError("气象资料内容校验失败")
        return self


def _record(**values) -> WeatherRecord:
    probe = WeatherRecord.model_construct(content_sha256="0" * 64, **values)
    values["content_sha256"] = digest(probe.model_dump(exclude={"content_sha256"}))
    return WeatherRecord.model_validate(values)


_DDL = (
    "CREATE TABLE m1_weather_extension(version INTEGER PRIMARY KEY CHECK(version=1))",
    "INSERT INTO m1_weather_extension VALUES(1)",
    """CREATE TABLE m1_weather_records(
        owner TEXT NOT NULL, weather_id TEXT NOT NULL, version INTEGER NOT NULL,
        etag INTEGER NOT NULL, state TEXT NOT NULL, document TEXT NOT NULL, sha256 TEXT NOT NULL,
        PRIMARY KEY(weather_id,version))""",
    """CREATE TABLE m1_weather_region_links(
        weather_id TEXT NOT NULL, version INTEGER NOT NULL, region_id TEXT NOT NULL, region_version INTEGER NOT NULL,
        PRIMARY KEY(weather_id,version,region_id,region_version),
        FOREIGN KEY(weather_id,version) REFERENCES m1_weather_records(weather_id,version))""",
)

_CURRENT_WEATHER_DDL = """CREATE TABLE IF NOT EXISTS m1_weather_region_current(
    owner TEXT NOT NULL, region_id TEXT NOT NULL, region_version INTEGER NOT NULL,
    weather_id TEXT NOT NULL, weather_version INTEGER NOT NULL,
    PRIMARY KEY(owner,region_id,region_version),
    FOREIGN KEY(weather_id,weather_version) REFERENCES m1_weather_records(weather_id,version))"""


def _current_weather_table_available(db: sqlite3.Connection) -> bool:
    return bool(db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='m1_weather_region_current'"
    ).fetchone())


def _ensure_current_weather_table(db: sqlite3.Connection) -> None:
    """Add the active-weather pointer without changing historical weather records."""
    if _current_weather_table_available(db):
        return
    db.execute(_CURRENT_WEATHER_DDL)
    for action in ("INSERT", "UPDATE", "DELETE"):
        db.execute(
            f"CREATE TRIGGER guard_m1_weather_region_current_{action.lower()} "
            f"BEFORE {action} ON m1_weather_region_current "
            "WHEN m1_weather_write()!=1 BEGIN SELECT RAISE(ABORT,'weather service required'); END"
        )


def weather_extension_available(path: str | Path) -> bool:
    with sqlite3.connect(Path(path).resolve()) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='m1_weather_extension'").fetchone())


def migrate_weather_extension(path: str | Path) -> Path | None:
    """Atomically add weather tables without altering existing M1 records."""
    path = Path(path).resolve()
    base = SQLiteRepository(path)
    base.close()
    with sqlite3.connect(path, isolation_level=None) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='m1_weather_extension'").fetchone():
            if db.execute("SELECT version FROM m1_weather_extension").fetchall() != [(1,)]:
                raise M1Error("migration_error", "气象与风况", "资料扩展版本不支持")
            db.create_function("m1_weather_write", 0, lambda: 1)
            db.execute("BEGIN IMMEDIATE")
            try:
                _ensure_current_weather_table(db)
                db.commit()
            except BaseException:
                db.rollback()
                raise
            return None
        backup = path.with_name(path.name + ".pre_weather_" + uuid4().hex + ".sqlite")
        with sqlite3.connect(backup) as target:
            db.backup(target)
        db.execute("BEGIN IMMEDIATE")
        try:
            for sql in _DDL:
                db.execute(sql)
            _ensure_current_weather_table(db)
            for table in ("m1_weather_records", "m1_weather_region_links"):
                for action in ("INSERT", "UPDATE", "DELETE"):
                    db.execute(
                        f"CREATE TRIGGER guard_{table}_{action.lower()} BEFORE {action} ON {table} "
                        "WHEN m1_weather_write()!=1 BEGIN SELECT RAISE(ABORT,'weather service required'); END"
                    )
            db.execute(
                """CREATE TRIGGER m1_weather_used_immutable BEFORE UPDATE ON m1_weather_records
                WHEN OLD.state='used' AND NEW.document!=OLD.document
                BEGIN SELECT RAISE(ABORT,'used weather immutable'); END"""
            )
            db.commit()
        except BaseException:
            db.rollback()
            raise
        return backup


class WeatherRepository:
    def __init__(self, path: str | Path, *, readonly: bool = False):
        self.path = Path(path).resolve()
        if not readonly:
            migrate_weather_extension(self.path)
        elif not weather_extension_available(self.path):
            raise M1Error("weather_extension_missing", "气象与风况", "尚无已保存的气象资料")
        uri = f"file:{self.path.as_posix()}?mode={'ro' if readonly else 'rw'}"
        self.db = sqlite3.connect(uri, uri=True, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys=ON")
        self._write = 0
        self.db.create_function("m1_weather_write", 0, lambda: self._write)

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    @contextmanager
    def writing(self):
        self._write += 1
        try:
            yield
        finally:
            self._write -= 1

    def get(self, owner: str, weather_id: str, version: int) -> WeatherRecord:
        row = self.db.execute(
            "SELECT document,sha256,owner FROM m1_weather_records WHERE weather_id=? AND version=?",
            (weather_id, version),
        ).fetchone()
        if not row or row[2] != owner:
            raise M1Error("weather_not_found", "气象与风况", "当前项目不存在该气象资料")
        record = WeatherRecord.model_validate(parse_json(row[0]))
        if digest(record) != row[1] or record.owner_workspace_id != owner:
            raise M1Error("artifact_integrity_error", "气象与风况", "气象资料内容不一致")
        links = tuple(self.db.execute(
            "SELECT region_id,region_version FROM m1_weather_region_links WHERE weather_id=? AND version=? ORDER BY region_id,region_version",
            (weather_id, version),
        ))
        expected = tuple(sorted((item.region_id, item.region_version) for item in record.regions))
        if links != expected:
            raise M1Error("artifact_integrity_error", "适用区域", "气象资料与区域关联不一致")
        return record

    def list_latest(self, owner: str) -> tuple[WeatherRecord, ...]:
        rows = self.db.execute(
            "SELECT weather_id,MAX(version) FROM m1_weather_records WHERE owner=? GROUP BY weather_id ORDER BY weather_id",
            (owner,),
        ).fetchall()
        return tuple(self.get(owner, weather_id, version) for weather_id, version in rows)

    def current_for_region(self, owner: str, region_id: str, region_version: int) -> WeatherRecord | None:
        if not _current_weather_table_available(self.db):
            return None
        row = self.db.execute(
            """SELECT weather_id,weather_version FROM m1_weather_region_current
            WHERE owner=? AND region_id=? AND region_version=?""",
            (owner, region_id, region_version),
        ).fetchone()
        if not row:
            return None
        record = self.get(owner, row[0], int(row[1]))
        if (region_id, region_version) not in {
            (item.region_id, item.region_version) for item in record.regions
        }:
            raise M1Error("artifact_integrity_error", "当前区域气象", "当前气象与区域关联不一致")
        return record

    def set_current_for_region(self, owner: str, region_id: str, region_version: int,
                               weather_id: str, weather_version: int) -> None:
        record = self.get(owner, weather_id, weather_version)
        if record.mode != "representative":
            raise M1Error("weather_mode_invalid", "当前区域气象", "固定气象必须使用代表风况资料")
        if (region_id, region_version) not in {
            (item.region_id, item.region_version) for item in record.regions
        }:
            raise M1Error("region_mismatch", "当前区域气象", "所选气象不适用于当前区域")
        with self.writing():
            self.db.execute(
                """INSERT INTO m1_weather_region_current
                (owner,region_id,region_version,weather_id,weather_version) VALUES(?,?,?,?,?)
                ON CONFLICT(owner,region_id,region_version) DO UPDATE SET
                weather_id=excluded.weather_id,weather_version=excluded.weather_version""",
                (owner, region_id, region_version, weather_id, weather_version),
            )

    def put(self, value: WeatherRecord, old: WeatherRecord | None):
        value = WeatherRecord.model_validate(value)
        with self.writing():
            if old is None:
                self.db.execute(
                    "INSERT INTO m1_weather_records VALUES(?,?,?,?,?,?,?)",
                    (value.owner_workspace_id, value.weather_id, value.version, value.etag,
                     value.state, canonical(value), digest(value)),
                )
            else:
                if old.state == "used" or (value.weather_id, value.version) != (old.weather_id, old.version):
                    raise M1Error("immutable_version", "气象与风况", "已使用气象资料不能原地修改")
                changed = self.db.execute(
                    """UPDATE m1_weather_records SET etag=?,state=?,document=?,sha256=?
                    WHERE weather_id=? AND version=? AND etag=?""",
                    (value.etag, value.state, canonical(value), digest(value),
                     value.weather_id, value.version, old.etag),
                )
                if changed.rowcount != 1:
                    raise M1Error("version_conflict", "气象与风况", "气象资料已被其他操作修改")
                self.db.execute("DELETE FROM m1_weather_region_links WHERE weather_id=? AND version=?", (old.weather_id, old.version))
            for region in value.regions:
                self.db.execute("INSERT INTO m1_weather_region_links VALUES(?,?,?,?)", (
                    value.weather_id, value.version, region.region_id, region.region_version,
                ))

    def insert_next(self, value: WeatherRecord):
        with self.writing():
            self.db.execute(
                "INSERT INTO m1_weather_records VALUES(?,?,?,?,?,?,?)",
                (value.owner_workspace_id, value.weather_id, value.version, value.etag,
                 value.state, canonical(value), digest(value)),
            )
            for region in value.regions:
                self.db.execute("INSERT INTO m1_weather_region_links VALUES(?,?,?,?)", (
                    value.weather_id, value.version, region.region_id, region.region_version,
                ))


class WeatherService:
    """Validated persistence only; no publication or solver entry exists."""
    def __init__(self, repository: WeatherRepository, *, owner_workspace_id: str):
        self.repository = repository
        self.owner = owner_workspace_id

    def regions(self) -> tuple[RegionBinding, ...]:
        rows = self.repository.db.execute(
            "SELECT id,MAX(version) FROM region_aggregates WHERE owner=? GROUP BY id ORDER BY id", (self.owner,)
        ).fetchall()
        result = []
        for region_id, version in rows:
            row = self.repository.db.execute(
                "SELECT document FROM region_aggregates WHERE id=? AND version=? AND owner=?",
                (region_id, version, self.owner),
            ).fetchone()
            aggregate = RegionAggregate.model_validate(parse_json(row[0]))
            project = next(member for member in aggregate.members if member.ref.kind == "project_record")
            result.append(RegionBinding(
                region_id=region_id, region_version=version,
                region_name=project.payload()["project_name"],
            ))
        return tuple(sorted(result, key=lambda item: item.region_name))

    def list(self) -> tuple[WeatherRecord, ...]:
        return self.repository.list_latest(self.owner)

    def get(self, weather_id: str, version: int) -> WeatherRecord:
        return self.repository.get(self.owner, weather_id, version)

    def candidates_for_region(self, region_id: str, region_version: int) -> tuple[WeatherRecord, ...]:
        identity = (region_id, region_version)
        return tuple(record for record in self.list() if identity in {
            (item.region_id, item.region_version) for item in record.regions
        })

    def current_for_region(self, region_id: str, region_version: int) -> tuple[WeatherRecord | None, str]:
        """Resolve the region weather; a single representative record is unambiguous."""
        explicit = self.repository.current_for_region(self.owner, region_id, region_version)
        if explicit is not None:
            return explicit, "confirmed"
        candidates = tuple(item for item in self.candidates_for_region(region_id, region_version)
                           if item.mode == "representative")
        if len(candidates) == 1:
            return candidates[0], "unique"
        return None, "missing" if not candidates else "ambiguous"

    def set_current_for_region(self, region_id: str, region_version: int,
                               weather_id: str, weather_version: int) -> WeatherRecord:
        with self.repository.transaction():
            self.repository.set_current_for_region(
                self.owner, region_id, region_version, weather_id, weather_version
            )
        return self.repository.get(self.owner, weather_id, weather_version)

    def adopt_saved_if_unambiguous(self, record: WeatherRecord) -> None:
        """Keep an existing active weather identity on its new saved version.

        A newly introduced second weather identity is never selected silently.
        """
        if record.mode != "representative":
            return
        with self.repository.transaction():
            for binding in record.regions:
                current = self.repository.current_for_region(
                    self.owner, binding.region_id, binding.region_version
                )
                candidates = tuple(item for item in self.candidates_for_region(
                    binding.region_id, binding.region_version
                ) if item.mode == "representative")
                if current is None and len(candidates) == 1:
                    self.repository.set_current_for_region(
                        self.owner, binding.region_id, binding.region_version,
                        record.weather_id, record.version,
                    )
                elif current is not None and current.weather_id == record.weather_id:
                    self.repository.set_current_for_region(
                        self.owner, binding.region_id, binding.region_version,
                        record.weather_id, record.version,
                    )

    def save(self, *, name: str, measurement_height_m: float, ambient_temperature_c: float,
             ambient_absolute_pressure_kpa: float, region_identities: tuple[tuple[str, int], ...],
             mode: Literal["representative", "wind_rose"],
             representative_wind: RepresentativeWind | None,
             wind_rose_rows: tuple[JointWindCondition, ...], station_name: str | None,
             station_location: str | None, statistics_start_date: str | None,
             statistics_end_date: str | None, data_source: str | None, notes: str | None,
             weather_id: str | None = None, version: int | None = None,
             expected_etag: int | None = None) -> WeatherRecord:
        available = {(item.region_id, item.region_version): item for item in self.regions()}
        if not region_identities or not set(region_identities) <= set(available):
            raise M1Error("region_mismatch", "适用区域", "请选择当前项目中已保存的区域")
        regions = tuple(available[key] for key in sorted(region_identities))
        text = lambda value: None if value is None or not value.strip() else value.strip()
        base = dict(
            owner_workspace_id=self.owner, name=name.strip(), measurement_height_m=measurement_height_m,
            ambient_temperature_c=ambient_temperature_c,
            ambient_absolute_pressure_kpa=ambient_absolute_pressure_kpa, regions=regions, mode=mode,
            representative_wind=representative_wind, wind_rose_rows=wind_rose_rows,
            station_name=text(station_name), station_location=text(station_location),
            statistics_start_date=text(statistics_start_date), statistics_end_date=text(statistics_end_date),
            data_source=text(data_source), notes=text(notes),
        )
        if weather_id is None:
            value = _record(weather_id=uuid4().hex, version=1, etag=1, state="saved", **base)
            with self.repository.transaction():
                self.repository.put(value, None)
            return value
        if version is None or expected_etag is None:
            raise M1Error("input_missing", "气象与风况", "缺少当前气象资料状态")
        old = self.repository.get(self.owner, weather_id, version)
        probe = _record(weather_id=weather_id, version=version, etag=old.etag, state=old.state, **base)
        if probe.model_dump(exclude={"etag", "content_sha256"}) == old.model_dump(exclude={"etag", "content_sha256"}):
            return old
        if old.etag != expected_etag:
            raise M1Error("version_conflict", "气象与风况", "气象资料已被其他操作修改")
        if old.state == "used":
            value = _record(weather_id=weather_id, version=version + 1, etag=1, state="saved", **base)
            with self.repository.transaction():
                self.repository.insert_next(value)
            return value
        value = _record(weather_id=weather_id, version=version, etag=old.etag + 1, state="saved", **base)
        with self.repository.transaction():
            self.repository.put(value, old)
        return value


__all__ = [
    "WEATHER_SCHEMA_VERSION", "COMPASS_16", "STABILITIES", "RegionBinding",
    "RepresentativeWind", "JointWindCondition", "WeatherRecord",
    "WeatherRepository", "WeatherService", "weather_extension_available",
    "migrate_weather_extension",
]
