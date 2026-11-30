"""Read-only Module-1 sources used by the engineer-facing Module-2 editor.

The adapter never writes Module-1 data and never calls a solver.  It translates
only already validated Module-1 UI records into the raw values owned by a
versioned Module-2 scene draft.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

from modules.module1_basic_data.gas_composition import PROPERTY_LIBRARY
from modules.module1_basic_data.region_repository import RegionRepository, region_extension_available

from .m1_gas import GasCompositionManager
from .m1_weather import WeatherManager
from modules.module1_basic_data.monitor_points import MonitorPointRepository, extension_available as monitor_extension_available


@dataclass(frozen=True)
class StationSource:
    station_id: str
    name: str
    x_m: float
    y_m: float
    surface_category: str | None


@dataclass(frozen=True)
class RegionSource:
    aggregate_id: str
    version: int
    name: str
    state: str
    coordinate_system: dict[str, Any]
    coordinate_record_id: str
    stations: tuple[StationSource, ...]
    x_min_m: float
    x_max_m: float
    y_min_m: float
    y_max_m: float
    content_sha256: str


@dataclass(frozen=True)
class MonitorSource:
    point_id: str
    version: int
    name: str
    x_m: float
    y_m: float
    height_m: float


@dataclass(frozen=True)
class SourceResolution:
    record: Any | None
    status: str
    message: str


class ScenarioSourceCatalog:
    """Project-isolated, read-only lookup for scene source selection."""

    def __init__(self, session):
        self.session = session
        self.gas = GasCompositionManager(session)
        self.weather = WeatherManager(session)

    @staticmethod
    def _region_source(aggregate) -> RegionSource:
        coordinate = next(
            member for member in aggregate.members
            if member.ref.kind == "coordinate_system"
        )
        stations = tuple(sorted((
            StationSource(
                station_id=member.ref.record_id,
                name=member.payload()["well_name"],
                x_m=float(member.payload()["x_m"]),
                y_m=float(member.payload()["y_m"]),
                surface_category=member.payload().get("surface_category_default"),
            )
            for member in aggregate.members if member.ref.kind == "well_record"
        ), key=lambda item: item.name))
        return RegionSource(
            aggregate_id=aggregate.aggregate_id,
            version=aggregate.version,
            name=aggregate.calibration.region_name,
            state=aggregate.state,
            coordinate_system=dict(coordinate.payload()),
            coordinate_record_id=coordinate.ref.record_id,
            stations=stations,
            x_min_m=0.0,
            x_max_m=float(aggregate.calibration.east_west_m),
            y_min_m=0.0,
            y_max_m=float(aggregate.calibration.north_south_m),
            content_sha256=aggregate.asset_sha256,
        )

    def _region_repository(self):
        document = self.session.document
        if document is None or not document.m1_database:
            return None
        database = Path(document.m1_database)
        if not database.is_file() or not region_extension_available(database):
            return None
        return RegionRepository(database, readonly=True)

    def regions(self) -> tuple[RegionSource, ...]:
        document = self.session.document
        repository = self._region_repository()
        if repository is None or document is None:
            return ()
        try:
            result = [self._region_source(aggregate)
                      for aggregate in repository.list_aggregates(document.workspace_id)]
            return tuple(sorted(result, key=lambda item: item.name))
        finally:
            repository.close()

    def region(self, aggregate_id: str, version: int) -> RegionSource:
        document = self.session.document
        repository = self._region_repository()
        if repository is None or document is None:
            raise ValueError("当前项目没有可读取的区域资料。")
        try:
            return self._region_source(
                repository.aggregate(document.workspace_id, aggregate_id, version)
            )
        finally:
            repository.close()

    def gas_records(self, region: RegionSource, station_id: str):
        current=self.gas.current(region.aggregate_id,region.version,station_id)
        if current is not None:return (current,)
        records = self.gas.list(region.aggregate_id, region.version)
        return tuple(
            record for record in records
            if station_id in record.station_ids
        )

    def current_gas(self, region: RegionSource, station_id: str,
                    preferred_id: str | None = None) -> SourceResolution:
        current=self.gas.current(region.aggregate_id,region.version,station_id)
        if current is not None:return SourceResolution(current,"current","已采用当前基础数据。")
        records = tuple(r for r in self.gas_records(region, station_id) if r.region_version==region.version)
        if not records:
            return SourceResolution(None, "missing", "所选井站尚未关联天然气组成。")
        if preferred_id:
            same = tuple(item for item in records if item.composition_id == preferred_id)
            if same:
                newest = max(same, key=lambda item: item.version)
                return SourceResolution(newest, "updated", "已采用该气质资料的最新版本。")
        if len(records) == 1:
            return SourceResolution(records[0], "unique", "已自动采用井站唯一气质资料。")
        return SourceResolution(
            None, "ambiguous",
            "所选井站关联了多套天然气组成，请到基础数据管理确认当前采用资料。",
        )

    def weather_records(self, region: RegionSource):
        identity = (region.aggregate_id, region.version)
        return tuple(
            record for record in self.weather.list()
            if identity in {(binding.region_id, binding.region_version) for binding in record.regions}
        )

    def current_weather(self, region: RegionSource) -> SourceResolution:
        try:
            record, status = self.weather.current_for_region(
                region.aggregate_id, region.version
            )
        except Exception as error:
            return SourceResolution(None, "invalid", str(error))
        if record is not None:
            message = ("已采用当前区域确认的固定气象。" if status == "confirmed"
                       else "当前区域只有一套固定气象，已自动采用。")
            return SourceResolution(record, status, message)
        candidates = self.weather_records(region)
        representative = tuple(item for item in candidates if item.mode == "representative")
        if not candidates:
            message = "当前区域尚未保存气象资料。"
        elif not representative:
            message = "当前区域只有风玫瑰资料，计算所需的固定代表气象尚未确认。"
        else:
            message = "当前区域存在多套固定气象，请到基础数据管理确认一套当前气象。"
        return SourceResolution(None, status, message)

    def monitor_points(self, region: RegionSource) -> tuple[MonitorSource, ...]:
        document = self.session.document
        if document is None or not document.m1_database:
            return ()
        database = Path(document.m1_database)
        if not database.is_file() or not monitor_extension_available(database):
            return ()
        repository = MonitorPointRepository(database, readonly=True)
        try:
            return tuple(MonitorSource(item.point_id, item.version, item.name, float(item.x_m), float(item.y_m), float(item.height_m))
                         for item in repository.list(document.workspace_id, region.aggregate_id, region.version))
        finally:
            repository.close()


_PROPERTIES = {item.code: item for item in PROPERTY_LIBRARY}
_MODEL_IDS = {"C1": "CH4"}


def gas_components(record) -> list[dict[str, Any]]:
    """Project one saved M1 composition without normalising or replacing values."""

    total = math.fsum(float(value) for value in record.adopted_mol_percent.values())
    if not math.isfinite(total) or abs(total - 100.0) > 1.0e-4:
        raise ValueError("天然气组成合计应为100%，请检查模块1资料。")
    result = []
    for code, percent in record.adopted_mol_percent.items():
        value = float(percent)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError(f"组分{code}的含量不是有效非负数值。")
        if value == 0.0:
            continue
        prop = _PROPERTIES[code]
        molar_mass = (
            record.c6_plus_molar_mass_g_mol
            if code == "C6+" else prop.molar_mass_g_mol
        )
        if molar_mass is None or not math.isfinite(float(molar_mass)) or float(molar_mass) <= 0.0:
            raise ValueError(f"组分{code}缺少可采用的摩尔质量。")
        result.append({
            "component_id": _MODEL_IDS.get(code, code),
            "component_name": prop.name_zh,
            "mole_fraction": value / 100.0,
            "molar_mass_kg_mol": float(molar_mass) / 1000.0,
        })
    from common.gas_identity import canonical_components
    canonical_components(result)
    return result


def meteorological_wind_vector(direction_deg: float, speed_m_s: float) -> tuple[float, float]:
    """Meteorological from-direction to east/north transport vector."""

    if type(direction_deg) not in (int, float) or not math.isfinite(direction_deg):
        raise ValueError("来风方向角必须是有限数值。")
    if type(speed_m_s) not in (int, float) or not math.isfinite(speed_m_s) or speed_m_s < 0.0:
        raise ValueError("风速必须是有效非负数值。")
    angle = float(direction_deg) % 360.0
    speed = float(speed_m_s)
    cardinal = {
        0.0: (0.0, -speed),
        90.0: (-speed, 0.0),
        180.0: (0.0, speed),
        270.0: (speed, 0.0),
    }
    if angle in cardinal:
        return cardinal[angle]
    radians = math.radians(angle)
    return -speed * math.sin(radians), -speed * math.cos(radians)


def component_rows(components) -> dict[str, tuple[float, float, str]]:
    """Return model component rows as mol%, molar mass and display name."""

    reverse = {value: key for key, value in _MODEL_IDS.items()}
    result = {}
    for item in components or ():
        code = reverse.get(item.get("component_id"), item.get("component_id"))
        if code not in _PROPERTIES:
            continue
        prop = _PROPERTIES[code]
        mass = item.get("molar_mass_kg_mol")
        if mass is None and prop.molar_mass_g_mol is not None:
            mass = prop.molar_mass_g_mol / 1000.0
        if mass is None:
            continue
        result[code] = (
            float(item["mole_fraction"]) * 100.0,
            float(mass),
            str(item.get("component_name") or prop.name_zh),
        )
    return result


__all__ = [
    "MonitorSource", "RegionSource", "ScenarioSourceCatalog", "SourceResolution", "StationSource",
    "component_rows", "gas_components", "meteorological_wind_vector",
]
