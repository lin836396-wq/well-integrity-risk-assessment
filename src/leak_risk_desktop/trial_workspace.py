"""Explicit internal-trial lane; formal ScenarioWorkspace remains unchanged.

Version internal_trial_v0.1. User adoption is never an M1 approval. Native M2
and M3 validation, versioning and warning confirmation are still mandatory.
"""
from .scenario_workspace import ScenarioWorkspace
from .scenario_sources import ScenarioSourceCatalog
from modules.module2_scenario.scenario import DEGADIS, plain

LANE = "internal_trial_v0.1"

def model_coordinates(value):
    """Project M1 metadata into the exact common M3 coordinate fields.

    Single-control-point images have no EPSG claim. Preserve origin/axes/units;
    M1 lifecycle and calibration metadata remain in the source record.
    """
    from contracts.m3_input import CoordinateSystem
    result={k:value[k] for k in CoordinateSystem.model_fields if k in value}
    result.setdefault('epsg_code',None)
    return CoordinateSystem.model_validate(result).model_dump(mode='json')


class TrialScenarioWorkspace(ScenarioWorkspace):
    def _source_check(self, doc):
        w = self._workspace(doc)
        if doc.publication is not None:
            return super()._source_check(doc)
        if doc.scenario.calculation_mode == DEGADIS:
            return super()._source_check(doc)
        records = [plain(x) for x in doc.scenario.upstream_records]
        regions = [r for r in records if r.get("source_type") == "m1_region_selection"]
        if len(regions) != 1:
            raise ValueError("请在基础资料页选择当前项目的区域和井站，再保存场景。")
        r = regions[0]
        region = ScenarioSourceCatalog(self.session).region(r["record_id"], int(r["version"]))
        if not any(s.station_id == r["station_id"] for s in region.stations):
            raise ValueError("所选井站不属于本区域。")
        if region.content_sha256 != r["source_sha256"]:
            raise ValueError("区域底图已改变，请重新采用资料。")
        if r.get('map_bounds_m') != [region.x_min_m,region.x_max_m,region.y_min_m,region.y_max_m]:
            raise ValueError('地图标定范围缺失或已改变，请重新采用区域资料并保存场景。')
        station=next(s for s in region.stations if s.station_id==r['station_id'])
        if r.get('station_xy_m') != [station.x_m,station.y_m]:
            raise ValueError('井站位置缺失或已改变，请重新采用区域资料；旧结果仍使用原采用值。')
        values = plain(doc.scenario.model_parameters.values)
        if values.get("coordinate_system") != model_coordinates(region.coordinate_system):
            raise ValueError("场景坐标与所选区域不一致。")
        if not any(r.get("source_type") == "m1_gas_composition" for r in records):
            raise ValueError("请选择或填写天然气组成并保存采用值。")
        # No publication, no approval or quality elevation is generated here.
