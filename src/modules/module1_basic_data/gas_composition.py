"""Module 1 gas-composition UI storage extension.

This additive extension deliberately does not change ``GasMixture`` or the
M1-to-M2 publication contract.  It stores user-entered and adopted values,
normalisation provenance, and exact station associations in the existing M1
SQLite database until a later, separately approved publication workflow maps
the data to the frozen contract.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4
import math
import sqlite3

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictInt, StrictStr, field_validator, model_validator

from .contracts import canonical, digest, parse_json
from .repositories import M1Error, SQLiteRepository
from .region_contracts import RegionAggregate


PROPERTY_LIBRARY_VERSION = "m1_gas_property_library_v0.1"
COMPONENT_CODES = (
    "C1", "C2", "C3", "iC4", "nC4", "iC5", "nC5", "nC6", "C6+",
    "H2S", "CO2", "N2", "O2", "H2", "He", "H2O",
)


def _real(value: Any) -> float:
    if type(value) not in (int, float):
        raise ValueError("必须输入数值")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("必须输入有限数值")
    return result


Real = Annotated[float, BeforeValidator(_real)]
Percent = Annotated[Real, Field(ge=0.0, le=100.0)]
Positive = Annotated[Real, Field(gt=0.0)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always", allow_inf_nan=False)


class ComponentProperty(_StrictModel):
    code: StrictStr
    name_zh: StrictStr
    formula: StrictStr
    molar_mass_g_mol: Positive | None
    lfl_vol_percent: Positive | None = None
    ufl_vol_percent: Positive | None = None
    calculation_note: StrictStr
    source: StrictStr


class GasCompositionRecord(_StrictModel):
    composition_id: StrictStr
    version: StrictInt = Field(gt=0)
    etag: StrictInt = Field(gt=0)
    owner_workspace_id: StrictStr
    region_record_id: StrictStr
    region_version: StrictInt = Field(gt=0)
    name: StrictStr
    sample_period: StrictStr | None = None
    data_source: StrictStr | None = None
    notes: StrictStr | None = None
    raw_mol_percent: dict[str, Percent | None]
    adopted_mol_percent: dict[str, Percent]
    normalized: bool
    c6_plus_molar_mass_g_mol: Positive | None = None
    c6_plus_source: StrictStr | None = None
    station_scope: Literal["selected", "all_region"]
    station_ids: tuple[StrictStr, ...] = Field(min_length=1)
    property_library_version: Literal[PROPERTY_LIBRARY_VERSION] = PROPERTY_LIBRARY_VERSION
    state: Literal["saved", "used"] = "saved"
    content_sha256: StrictStr

    @field_validator("raw_mol_percent", "adopted_mol_percent")
    @classmethod
    def exact_components(cls, value):
        if set(value) != set(COMPONENT_CODES):
            raise ValueError("组分集合不完整")
        return {code: value[code] for code in COMPONENT_CODES}

    @field_validator("station_ids")
    @classmethod
    def unique_stations(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("井站选择重复")
        return tuple(value)

    @model_validator(mode="after")
    def consistent(self):
        total = math.fsum(self.adopted_mol_percent.values())
        if abs(total - 100.0) > 1.0e-8:
            raise ValueError("实际采用组成合计必须为100%")
        raw_total = math.fsum(value or 0.0 for value in self.raw_mol_percent.values())
        if self.normalized:
            if raw_total <= 0.0:
                raise ValueError("组分合计必须大于0才能归一化")
            expected = {code: (self.raw_mol_percent[code] or 0.0) * 100.0 / raw_total for code in COMPONENT_CODES}
            if any(abs(expected[code] - self.adopted_mol_percent[code]) > 1.0e-8 for code in COMPONENT_CODES):
                raise ValueError("归一化采用值与原始输入不一致")
        elif abs(raw_total - 100.0) > 1.0e-8 or any(
            abs((self.raw_mol_percent[code] or 0.0) - self.adopted_mol_percent[code]) > 1.0e-8
            for code in COMPONENT_CODES
        ):
            raise ValueError("未归一化组成必须以原始输入作为采用值且合计为100%")
        if self.adopted_mol_percent["C6+"] > 0.0 and (
            self.c6_plus_molar_mass_g_mol is None or not (self.c6_plus_source or "").strip()
        ):
            raise ValueError("C6+含量大于0时必须填写平均摩尔质量和来源说明")
        expected_hash = digest(self.model_dump(exclude={"content_sha256"}))
        if self.content_sha256 != expected_hash:
            raise ValueError("组成内容校验失败")
        return self


def _record(**values) -> GasCompositionRecord:
    probe = GasCompositionRecord.model_construct(content_sha256="0" * 64, **values)
    values["content_sha256"] = digest(probe.model_dump(exclude={"content_sha256"}))
    return GasCompositionRecord.model_validate(values)


# NIST Chemistry WebBook SRD 69 molecular weights are used for components not
# already fixed by the calculation code.  CH4/H2S notes expose the exact frozen
# code values instead of silently replacing them.  C6+ intentionally has none.
_NIST = "NIST Chemistry WebBook SRD 69"
PROPERTY_LIBRARY: tuple[ComponentProperty, ...] = (
    ComponentProperty(code="C1", name_zh="甲烷", formula="CH4", molar_mass_g_mol=16.0425,
                      lfl_vol_percent=5.0, ufl_vol_percent=15.0,
                      calculation_note="标准查询值为16.0425；模块4喷射火仍保留冻结16.043；LFL/UFL供受限VCE联动",
                      source="现有冻结计算常量及可燃极限数据集；" + _NIST),
    ComponentProperty(code="C2", name_zh="乙烷", formula="C2H6", molar_mass_g_mol=30.0690, calculation_note="供组成换算；当前受限DEGADIS不支持该组分", source=_NIST),
    ComponentProperty(code="C3", name_zh="丙烷", formula="C3H8", molar_mass_g_mol=44.0956, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="iC4", name_zh="异丁烷", formula="C4H10", molar_mass_g_mol=58.1222, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="nC4", name_zh="正丁烷", formula="C4H10", molar_mass_g_mol=58.1222, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="iC5", name_zh="异戊烷", formula="C5H12", molar_mass_g_mol=72.1488, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="nC5", name_zh="正戊烷", formula="C5H12", molar_mass_g_mol=72.1488, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="nC6", name_zh="正己烷", formula="C6H14", molar_mass_g_mol=86.1754, calculation_note="固定纯组分；与C6+分开", source=_NIST),
    ComponentProperty(code="C6+", name_zh="碳六及以上", formula="用户定义", molar_mass_g_mol=None, calculation_note="不是固定纯组分，必须填写样品平均摩尔质量", source="用户样品资料"),
    ComponentProperty(code="H2S", name_zh="硫化氢", formula="H2S", molar_mass_g_mol=34.081,
                      lfl_vol_percent=4.0, ufl_vol_percent=44.0,
                      calculation_note="模块1既有合同及DEGADIS采用34.081；模块4喷射火采用34.080；LFL/UFL供受限VCE联动",
                      source="现有冻结计算常量及可燃极限数据集；" + _NIST),
    ComponentProperty(code="CO2", name_zh="二氧化碳", formula="CO2", molar_mass_g_mol=44.0095, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="N2", name_zh="氮气", formula="N2", molar_mass_g_mol=28.0134, calculation_note="动态烟羽既有测试采用28.0134", source="现有冻结计算测试；" + _NIST),
    ComponentProperty(code="O2", name_zh="氧气", formula="O2", molar_mass_g_mol=31.9988, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="H2", name_zh="氢气", formula="H2", molar_mass_g_mol=2.01588, calculation_note="动态烟羽既有测试采用2.01588", source="现有冻结计算测试；" + _NIST),
    ComponentProperty(code="He", name_zh="氦气", formula="He", molar_mass_g_mol=4.002602, calculation_note="供组成换算", source=_NIST),
    ComponentProperty(code="H2O", name_zh="水（气相）", formula="H2O", molar_mass_g_mol=18.01528, calculation_note="DEGADIS参考物性采用18.01528", source="现有冻结计算常量；" + _NIST),
)


_DDL = (
    "CREATE TABLE m1_gas_extension(version INTEGER PRIMARY KEY CHECK(version=1))",
    "INSERT INTO m1_gas_extension VALUES(1)",
    """CREATE TABLE m1_gas_compositions(
        owner TEXT NOT NULL, region_id TEXT NOT NULL, region_version INTEGER NOT NULL,
        composition_id TEXT NOT NULL, version INTEGER NOT NULL, etag INTEGER NOT NULL,
        state TEXT NOT NULL, document TEXT NOT NULL, sha256 TEXT NOT NULL,
        PRIMARY KEY(composition_id,version))""",
    """CREATE TABLE m1_gas_station_links(
        composition_id TEXT NOT NULL, version INTEGER NOT NULL, station_id TEXT NOT NULL,
        PRIMARY KEY(composition_id,version,station_id),
        FOREIGN KEY(composition_id,version) REFERENCES m1_gas_compositions(composition_id,version))""",
)


def gas_extension_available(path: str | Path) -> bool:
    with sqlite3.connect(Path(path).resolve()) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='m1_gas_extension'").fetchone())


def migrate_gas_extension(path: str | Path) -> Path | None:
    """Add the gas UI tables without changing any existing M1 table."""
    path = Path(path).resolve()
    base = SQLiteRepository(path)
    base.close()
    with sqlite3.connect(path, isolation_level=None) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='m1_gas_extension'").fetchone():
            if db.execute("SELECT version FROM m1_gas_extension").fetchall() != [(1,)]:
                raise M1Error("migration_error", "天然气组成", "资料扩展版本不支持")
            return None
        backup = path.with_name(path.name + ".pre_gas_" + uuid4().hex + ".sqlite")
        with sqlite3.connect(backup) as target:
            db.backup(target)
        db.execute("BEGIN IMMEDIATE")
        try:
            for sql in _DDL:
                db.execute(sql)
            for table in ("m1_gas_compositions", "m1_gas_station_links"):
                for action in ("INSERT", "UPDATE", "DELETE"):
                    db.execute(
                        f"CREATE TRIGGER guard_{table}_{action.lower()} BEFORE {action} ON {table} "
                        "WHEN m1_gas_write()!=1 BEGIN SELECT RAISE(ABORT,'gas composition service required'); END"
                    )
            db.execute(
                """CREATE TRIGGER m1_gas_used_immutable BEFORE UPDATE ON m1_gas_compositions
                WHEN OLD.state='used' AND NEW.document!=OLD.document
                BEGIN SELECT RAISE(ABORT,'used composition immutable'); END"""
            )
            db.commit()
        except BaseException:
            db.rollback()
            raise
        return backup


class GasCompositionRepository:
    def __init__(self, path: str | Path, *, readonly: bool = False):
        self.path = Path(path).resolve()
        if not readonly:
            migrate_gas_extension(self.path)
        elif not gas_extension_available(self.path):
            raise M1Error("gas_extension_missing", "天然气组成", "尚无已保存的天然气组成")
        uri = f"file:{self.path.as_posix()}?mode={'ro' if readonly else 'rw'}"
        self.db = sqlite3.connect(uri, uri=True, isolation_level=None)
        self.db.execute("PRAGMA foreign_keys=ON")
        self._write = 0
        self.db.create_function("m1_gas_write", 0, lambda: self._write)
        if not readonly:
            self.db.execute("CREATE TABLE IF NOT EXISTS m1_gas_current(owner TEXT NOT NULL, region_id TEXT NOT NULL, region_version INTEGER NOT NULL, station_id TEXT NOT NULL, composition_id TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY(owner,region_id,region_version,station_id))")
            self.db.execute("CREATE TABLE IF NOT EXISTS m1_gas_physical_contents(fingerprint TEXT PRIMARY KEY,canonical TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS m1_gas_physical_refs(composition_id TEXT NOT NULL,version INTEGER NOT NULL,fingerprint TEXT NOT NULL,PRIMARY KEY(composition_id,version))")

    def select_current(self,value):
        from common.composition_source import rows_from_percent
        from common.gas_identity import canonical_components,fingerprint
        import json
        identity=canonical_components(rows_from_percent(value.adopted_mol_percent,value.c6_plus_molar_mass_g_mol))
        physical=fingerprint(identity)
        self.db.execute('INSERT OR IGNORE INTO m1_gas_physical_contents VALUES(?,?)',(physical,json.dumps(identity,sort_keys=True)))
        self.db.execute('INSERT OR IGNORE INTO m1_gas_physical_refs VALUES(?,?,?)',(value.composition_id,value.version,physical))
        for station in value.station_ids:
            self.db.execute("INSERT OR REPLACE INTO m1_gas_current VALUES(?,?,?,?,?,?)",
                (value.owner_workspace_id,value.region_record_id,value.region_version,station,value.composition_id,value.version))

    def current(self,owner,region_id,region_version,station_id):
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name='m1_gas_current'").fetchone():return None
        row=self.db.execute("SELECT composition_id,version FROM m1_gas_current WHERE owner=? AND region_id=? AND region_version=? AND station_id=?",
                            (owner,region_id,region_version,station_id)).fetchone()
        return self.get(owner,*row) if row else None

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

    def get(self, owner: str, composition_id: str, version: int) -> GasCompositionRecord:
        row = self.db.execute(
            "SELECT document,sha256,owner FROM m1_gas_compositions WHERE composition_id=? AND version=?",
            (composition_id, version),
        ).fetchone()
        if not row or row[2] != owner:
            raise M1Error("composition_not_found", "天然气组成", "当前项目不存在该天然气组成")
        record = GasCompositionRecord.model_validate(parse_json(row[0]))
        if digest(record) != row[1] or record.owner_workspace_id != owner:
            raise M1Error("artifact_integrity_error", "天然气组成", "天然气组成内容不一致")
        links = tuple(r[0] for r in self.db.execute(
            "SELECT station_id FROM m1_gas_station_links WHERE composition_id=? AND version=? ORDER BY station_id",
            (composition_id, version),
        ))
        if links != tuple(sorted(record.station_ids)):
            raise M1Error("artifact_integrity_error", "适用井站", "天然气组成与井站关联不一致")
        return record

    def list_latest(self, owner: str, region_id: str) -> tuple[GasCompositionRecord, ...]:
        rows = self.db.execute(
            """SELECT composition_id,MAX(version) FROM m1_gas_compositions
            WHERE owner=? AND region_id=? GROUP BY composition_id ORDER BY composition_id""",
            (owner, region_id),
        ).fetchall()
        return tuple(self.get(owner, cid, version) for cid, version in rows)

    def put(self, value: GasCompositionRecord, old: GasCompositionRecord | None):
        value = GasCompositionRecord.model_validate(value)
        with self.writing():
            if old is None:
                self.db.execute(
                    "INSERT INTO m1_gas_compositions VALUES(?,?,?,?,?,?,?,?,?)",
                    (value.owner_workspace_id, value.region_record_id, value.region_version, value.composition_id,
                     value.version, value.etag, value.state, canonical(value), digest(value)),
                )
            else:
                if old.state == "used" or (value.composition_id, value.version) != (old.composition_id, old.version):
                    raise M1Error("immutable_version", "天然气组成", "已使用组成不能原地修改")
                changed = self.db.execute(
                    """UPDATE m1_gas_compositions SET etag=?,state=?,document=?,sha256=?
                    WHERE composition_id=? AND version=? AND etag=?""",
                    (value.etag, value.state, canonical(value), digest(value), value.composition_id, value.version, old.etag),
                )
                if changed.rowcount != 1:
                    raise M1Error("version_conflict", "天然气组成", "天然气组成已被其他操作修改")
                self.db.execute("DELETE FROM m1_gas_station_links WHERE composition_id=? AND version=?", (old.composition_id, old.version))
            for station_id in value.station_ids:
                self.db.execute("INSERT INTO m1_gas_station_links VALUES(?,?,?)", (value.composition_id, value.version, station_id))

    def insert_next(self, value: GasCompositionRecord):
        with self.writing():
            self.db.execute(
                "INSERT INTO m1_gas_compositions VALUES(?,?,?,?,?,?,?,?,?)",
                (value.owner_workspace_id, value.region_record_id, value.region_version, value.composition_id,
                 value.version, value.etag, value.state, canonical(value), digest(value)),
            )
            for station_id in value.station_ids:
                self.db.execute("INSERT INTO m1_gas_station_links VALUES(?,?,?)", (value.composition_id, value.version, station_id))


class GasCompositionService:
    """Validated persistence; it intentionally exposes no publication method."""

    def __init__(self, repository: GasCompositionRepository, *, owner_workspace_id: str):
        self.repository = repository
        self.owner = owner_workspace_id

    def _region(self, region_id: str, region_version: int) -> RegionAggregate:
        row = self.repository.db.execute(
            "SELECT document FROM region_aggregates WHERE id=? AND version=? AND owner=?",
            (region_id, region_version, self.owner),
        ).fetchone()
        if not row:
            raise M1Error("region_not_found", "适用井站", "请选择当前项目中已保存的区域")
        return RegionAggregate.model_validate(parse_json(row[0]))

    def stations(self, region_id: str, region_version: int) -> tuple[tuple[str, str], ...]:
        region = self._region(region_id, region_version)
        rows = (
            (member.ref.record_id, member.payload()["well_name"])
            for member in region.members if member.ref.kind == "well_record"
        )
        return tuple(sorted(rows, key=lambda item: item[1]))

    def list(self, region_id: str, region_version: int) -> tuple[GasCompositionRecord, ...]:
        self._region(region_id, region_version)
        return self.repository.list_latest(self.owner, region_id)

    def get(self, composition_id: str, version: int) -> GasCompositionRecord:
        return self.repository.get(self.owner, composition_id, version)

    def save(self, *, region_id: str, region_version: int, name: str, sample_period: str | None,
             data_source: str | None, notes: str | None, raw_mol_percent: dict[str, float | None],
             adopted_mol_percent: dict[str, float], normalized: bool,
             c6_plus_molar_mass_g_mol: float | None, c6_plus_source: str | None,
             station_scope: Literal["selected", "all_region"], station_ids: tuple[str, ...],
             composition_id: str | None = None, version: int | None = None, expected_etag: int | None = None,
             report_evidence: dict | None = None) -> GasCompositionRecord:
        from .gas_report_trace import store_report
        region = self._region(region_id, region_version)
        available = {member.ref.record_id for member in region.members if member.ref.kind == "well_record"}
        selected = tuple(sorted(available if station_scope == "all_region" else station_ids))
        if not selected or not set(selected) <= available:
            raise M1Error("station_mismatch", "适用井站", "请选择当前区域内的井站")
        text = lambda value: None if value is None or not value.strip() else value.strip()
        base = dict(
            owner_workspace_id=self.owner, region_record_id=region_id, region_version=region_version,
            name=name.strip(), sample_period=text(sample_period), data_source=text(data_source), notes=text(notes),
            raw_mol_percent=raw_mol_percent, adopted_mol_percent=adopted_mol_percent, normalized=normalized,
            c6_plus_molar_mass_g_mol=c6_plus_molar_mass_g_mol, c6_plus_source=text(c6_plus_source),
            station_scope=station_scope, station_ids=selected, property_library_version=PROPERTY_LIBRARY_VERSION,
        )
        from common.composition_source import rows_from_percent
        from common.gas_identity import compare_components
        def equivalent(a,b):
            return compare_components(rows_from_percent(a.adopted_mol_percent,a.c6_plus_molar_mass_g_mol),
                                      rows_from_percent(b.adopted_mol_percent,b.c6_plus_molar_mass_g_mol)).status=='compatible'
        if composition_id is None:
            candidate=_record(composition_id=uuid4().hex,version=1,etag=1,state="saved",**base)
            for existing in self.repository.list_latest(self.owner,region_id):
                if existing.region_version==region_version and existing.station_ids==selected and equivalent(candidate,existing):
                    with self.repository.transaction():
                        self.repository.select_current(existing)
                        store_report(self.repository, existing, report_evidence)
                    return existing
            value = _record(composition_id=uuid4().hex, version=1, etag=1, state="saved", **base)
            with self.repository.transaction():
                self.repository.put(value, None)
                self.repository.select_current(value)
                store_report(self.repository, value, report_evidence)
            return value
        if version is None or expected_etag is None:
            raise M1Error("input_missing", "天然气组成", "缺少当前组成状态")
        old = self.repository.get(self.owner, composition_id, version)
        probe = _record(composition_id=composition_id, version=version, etag=old.etag, state=old.state, **base)
        latest=self.repository.db.execute("SELECT MAX(version) FROM m1_gas_compositions WHERE composition_id=?",(composition_id,)).fetchone()[0]
        if old.etag != expected_etag or latest!=version:
            raise M1Error("version_conflict", "天然气组成", "天然气组成已被其他操作修改，请刷新当前版本")
        if equivalent(probe,old) and old.station_ids==selected and old.region_version==region_version:
            with self.repository.transaction():
                self.repository.select_current(old)
                store_report(self.repository, old, report_evidence)
            return old
        # Every physical change gets a new immutable version, including records
        # created before the former 'used' flag was propagated by all modules.
        value = _record(composition_id=composition_id, version=version + 1, etag=1, state="saved", **base)
        with self.repository.transaction():
            self.repository.insert_next(value)
            self.repository.select_current(value)
            store_report(self.repository, value, report_evidence)
        return value



__all__ = [
    "COMPONENT_CODES", "PROPERTY_LIBRARY", "PROPERTY_LIBRARY_VERSION", "ComponentProperty",
    "GasCompositionRecord", "GasCompositionRepository", "GasCompositionService",
    "gas_extension_available", "migrate_gas_extension",
]
