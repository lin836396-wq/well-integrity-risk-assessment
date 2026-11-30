"""Read-only spatial-result boundary for the module 6 GIS.

Only already-saved module results are accepted.  This module never invokes a
solver, interpolates missing nodes or changes a source concentration unit.
"""
from dataclasses import dataclass
from pathlib import Path
import math
from typing import Any, Protocol
from functools import cached_property
import numpy as np

from .m6_spatial import require_same_local_frame


@dataclass(frozen=True)
class ResultLayerSpec:
    source_module: int
    variables: tuple[str, ...]
    time_dependent: bool = False


RESULT_LAYERS = {
    'h2s': ResultLayerSpec(3, ('h2s_concentration',)),
    'gas': ResultLayerSpec(3, ('natural_gas_concentration',)),
    'gas_mass': ResultLayerSpec(3, ('natural_gas_mass_concentration',)),
    'contours': ResultLayerSpec(3, ('concentration_contours',)),
    'dynamic': ResultLayerSpec(3, ('h2s_concentration', 'natural_gas_concentration', 'concentration_contours'), True),
    'thermal': ResultLayerSpec(4, ('thermal_radiation',)),
    'overpressure': ResultLayerSpec(4, ('overpressure',)),
    'risk': ResultLayerSpec(5, ('individual_risk',)),
}


@dataclass(frozen=True)
class SpatialResultReference:
    layer_id: str
    region_id: str
    region_version: int
    crs_definition: Any
    variable: str
    unit: str
    source_reference: str

    time_values_s: tuple[float, ...] = ()

    def validate_for(self, context):
        """Validate placement metadata without reading, copying or changing values."""
        spec = RESULT_LAYERS.get(self.layer_id)
        if spec is None or self.variable not in spec.variables:
            raise ValueError('结果类型尚未接入此空间图层。')
        if self.region_id != context.region_id or type(self.region_version) is not int or self.region_version != context.version:
            raise ValueError('结果与当前区域或版本不一致，不能叠加。')
        require_same_local_frame(self.crs_definition, context.crs)
        if not isinstance(self.unit, str) or not self.unit.strip() or not isinstance(self.source_reference, str) or not self.source_reference.strip():
            raise ValueError('结果缺少单位或来源，暂不能展示。')
        times = self.time_values_s
        if not isinstance(times, tuple) or any(type(t) not in (int, float) or not math.isfinite(t) or t < 0 for t in times):
            raise ValueError('结果时间信息无效。')
        if any(a >= b for a, b in zip(times, times[1:])):
            raise ValueError('结果时间必须严格递增，不能补造时间步。')
        if spec.time_dependent and not times:
            raise ValueError('动态结果缺少原始时间信息，暂不能展示。')


class SpatialResultProvider(Protocol):
    def read_reference(self, layer_id: str, region_id: str, region_version: int) -> SpatialResultReference | None:
        """Return existing upstream metadata, or None; never execute a calculation."""
        ...


@dataclass(frozen=True)
class ConcentrationGrid:
    """One exact saved Cartesian concentration plane."""

    layer_id: str
    title: str
    unit: str
    x_m: np.ndarray
    y_m: np.ndarray
    values: np.ndarray
    source_reference: str
    volume_percent_factor: float | None = None
    lfl_vol_percent: float | None = None
    volume_basis: str = ''
    concentration_basis: str = ''

    @cached_property
    def volume_percent_values(self):
        values = self.values * self.volume_percent_factor
        values.setflags(write=False)
        return values

    def __post_init__(self):
        if self.layer_id not in ('h2s', 'gas', 'gas_mass'):
            raise ValueError('结果类型不是静态浓度图层。')
        if not self.unit.strip() or not self.source_reference.strip():
            raise ValueError('浓度结果缺少单位或来源。')
        x = np.asarray(self.x_m, dtype=float)
        y = np.asarray(self.y_m, dtype=float)
        values = np.asarray(self.values, dtype=float)
        if x.ndim != 2 or x.shape != y.shape or x.shape != values.shape or min(x.shape) < 2:
            raise ValueError('浓度结果网格形状不一致。')
        if not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
            raise ValueError('浓度结果坐标包含无效值。')
        if np.any(np.isfinite(values) & (values < 0)):
            raise ValueError('浓度结果包含负值。')
        if not np.any(np.isfinite(values)):
            raise ValueError('浓度结果没有可显示数值。')
        # The native grid is kept exact and immutable in the display boundary.
        for array in (x, y, values):
            array.setflags(write=False)
        object.__setattr__(self, 'x_m', x)
        object.__setattr__(self, 'y_m', y)
        object.__setattr__(self, 'values', values)


@dataclass(frozen=True)
class StaticDispersionResult:
    task_id: str
    task_name: str
    scenario_id: str
    scenario_version: int
    region_id: str
    region_version: int
    source_xy_m: tuple[float, float]
    evaluation_height_m: float
    crs_definition: dict
    layers: dict[str, ConcentrationGrid]

    def validate_for(self, context):
        if (self.region_id, self.region_version) != (context.region_id, context.version):
            raise ValueError('扩散结果与当前区域或版本不一致。')
        require_same_local_frame(self.crs_definition, context.crs)
        context.frame.local_to_display(*self.source_xy_m)
        reference_coordinates = None
        for layer in self.layers.values():
            context.frame.local_grid_to_display(layer.x_m, layer.y_m)
            coordinates = (layer.x_m, layer.y_m)
            if reference_coordinates is not None and not (
                    np.array_equal(reference_coordinates[0], coordinates[0]) and
                    np.array_equal(reference_coordinates[1], coordinates[1])):
                raise ValueError('稳态组分云图使用了不同空间网格，不能共同叠加。')
            reference_coordinates = coordinates
        return self


@dataclass(frozen=True)
class SteadyMonitorConcentration:
    """One display-time sample from an immutable steady scalar grid."""

    monitor_id: str
    monitor_name: str
    x_m: float
    y_m: float
    height_m: float
    layer_id: str
    unit: str
    value: float | None
    method: str
    reason: str = ''


def _steady_rectilinear_axes(layer: ConcentrationGrid):
    """Return ascending axes without changing the saved result arrays."""
    x = np.asarray(layer.x_m, dtype=float)
    y = np.asarray(layer.y_m, dtype=float)
    z = np.asarray(layer.values, dtype=float)
    scale = max(float(np.max(np.abs(x))), float(np.max(np.abs(y))), 1.0)
    atol = scale * 1e-10
    if (np.allclose(x, np.broadcast_to(x[0, :], x.shape), rtol=0., atol=atol) and
            np.allclose(y, np.broadcast_to(y[:, 0, None], y.shape), rtol=0., atol=atol)):
        xa, ya, za = x[0, :], y[:, 0], z
    elif (np.allclose(x, np.broadcast_to(x[:, 0, None], x.shape), rtol=0., atol=atol) and
          np.allclose(y, np.broadcast_to(y[0, :], y.shape), rtol=0., atol=atol)):
        xa, ya, za = x[:, 0], y[0, :], z.T
    else:
        return None, '结果不是可核验的矩形网格'
    if xa[0] > xa[-1]:
        xa, za = xa[::-1], za[:, ::-1]
    if ya[0] > ya[-1]:
        ya, za = ya[::-1], za[::-1, :]
    if np.any(np.diff(xa) <= 0) or np.any(np.diff(ya) <= 0):
        return None, '结果网格坐标不是严格递增序列'
    return (xa, ya, za), ''


def sample_static_monitor(result: StaticDispersionResult, monitor, layer_id: str) -> SteadyMonitorConcentration:
    """Sample the native steady scalar grid at one verified Module-1 point.

    The monitor height must equal the saved result plane.  Bilinear weights are
    applied to native scalar values only; the display smoothing cache and
    coloured pixels are deliberately outside this path.
    """
    layer = result.layers.get(layer_id)
    name = str(getattr(monitor, 'name', '') or getattr(monitor, 'point_id', '监测点'))
    identity = str(getattr(monitor, 'point_id', ''))
    x = float(monitor.x_m); y = float(monitor.y_m); height = float(monitor.height_m)
    unit = layer.unit if layer is not None else ''
    base = dict(monitor_id=identity, monitor_name=name, x_m=x, y_m=y, height_m=height,
                layer_id=layer_id, unit=unit, method='原始稳态浓度网格双线性取值')
    if layer is None:
        return SteadyMonitorConcentration(**base, value=None, reason='所选稳态结果没有该物质的浓度数据')
    tolerance = 1e-9 * max(abs(height), abs(result.evaluation_height_m), 1.0)
    if abs(height-result.evaluation_height_m) > tolerance:
        return SteadyMonitorConcentration(
            **base, value=None,
            reason=f'监测高度{height:g} m与结果平面{result.evaluation_height_m:g} m不一致',
        )
    normalized, reason = _steady_rectilinear_axes(layer)
    if normalized is None:
        return SteadyMonitorConcentration(**base, value=None, reason=reason)
    value, reason, _interpolated = sample_prepared_grid(normalized, x, y)
    return SteadyMonitorConcentration(**base, value=value, reason=reason)


def sample_prepared_grid(normalized, x, y):
    """Existing monitor bilinear rule on axes prepared at result selection.

    Zero-weight neighbours are ignored at exact nodes/edges. Positive-weight
    invalid nodes prevent interpolation; outside points are never extrapolated.
    """
    xa, ya, za = normalized
    if x < xa[0] or x > xa[-1] or y < ya[0] or y > ya[-1]:
        return None, '监测点位于稳态结果网格范围之外', False

    ix = min(max(int(np.searchsorted(xa, x, side='right')-1), 0), len(xa)-2)
    iy = min(max(int(np.searchsorted(ya, y, side='right')-1), 0), len(ya)-2)
    wx = float((x-xa[ix])/(xa[ix+1]-xa[ix]))
    wy = float((y-ya[iy])/(ya[iy+1]-ya[iy]))
    weighted = (
        (float(za[iy, ix]), (1.-wx)*(1.-wy)),
        (float(za[iy, ix+1]), wx*(1.-wy)),
        (float(za[iy+1, ix]), (1.-wx)*wy),
        (float(za[iy+1, ix+1]), wx*wy),
    )
    if any(weight > 1e-14 and not math.isfinite(value) for value, weight in weighted):
        return None, '监测点所在网格单元包含无效结果，未进行跨空洞插值', False
    value = math.fsum(value*weight for value, weight in weighted if weight > 1e-14)
    if not math.isfinite(value) or value < 0:
        return None, '监测点浓度不是有效非负数值', False
    # Match the established zero-weight tolerance, including display-transform
    # roundoff at a native node; this label does not change the sampled value.
    return value, '', sum(weight > 1e-14 for _value, weight in weighted) > 1


class TrialM3StaticResultProvider:
    """Read verified, immutable internal-run artifacts produced by module 3."""

    def __init__(self, runs):
        self.runs = runs

    @staticmethod
    def _region_identity(request):
        from .m6_gis_data import dispersion_region_identity
        return dispersion_region_identity(request)

    def read_task(self, task_id: str, context) -> StaticDispersionResult:
        request, state = self.runs.read(task_id)  # verifies request and every saved result hash
        if request.get('kind') != 'm3' or request.get('model') not in ('gaussian_briggs_v1.1', 'degadis_diagnostic_v0.1.2'):
            raise ValueError('所选任务不是可显示的扩散结果。')
        if state.get('status') != 'succeeded':
            status = state.get('status')
            message = str(state.get('message') or '状态未说明')
            if status in ('queued', 'running'):
                raise ValueError(f'扩散计算尚未完成：{message}')
            if status == 'failed':
                raise ValueError(f'扩散计算失败：{message}')
            if status == 'interrupted':
                raise ValueError(f'扩散计算上次未完成：{message}')
            if status == 'unavailable':
                raise ValueError(f'扩散结果文件校验失败：{message}')
            raise ValueError(f'扩散结果不可用：{message}')

        from .result_index import _steady, json_data, require

        if request.get('model') == 'degadis_diagnostic_v0.1.2':
            field_path = Path(self.runs.root) / task_id / 'degadis_field.json'
            field = json_data(field_path.read_bytes())
            require(field.get('schema_version') == 'degadis_total_gas_field_v1',
                    'contract_mismatch', '重气二维浓度场格式不一致')
            require(field.get('task_id') == task_id,
                    'identity_mismatch', '重气二维浓度场与当前任务不一致')
            region_id, region_version = self._region_identity(request)
            if (region_id, region_version) != (context.region_id, context.version):
                raise ValueError('重气结果与当前地图区域版本不一致。')
            crs = field['coordinate_system']
            require_same_local_frame(crs, context.crs)
            x = np.asarray(field['x_m'], dtype=float)
            y = np.asarray(field['y_m'], dtype=float)
            volume = np.asarray(field['total_volume_concentration_vol_percent'], dtype=float)
            mass = np.asarray(field['total_mass_concentration_kg_m3'], dtype=float)
            basis = str(field.get('basis') or '')
            layers = {
                'gas': ConcentrationGrid(
                    'gas', '重气总体体积浓度云图', 'vol%', x, y, volume,
                    str(field_path), 1.0, None, basis,
                ),
                'gas_mass': ConcentrationGrid(
                    'gas_mass', '重气总体质量浓度云图', 'kg/m³', x, y, mass,
                    str(field_path), concentration_basis=basis,
                ),
            }
            result = StaticDispersionResult(
                task_id=task_id,
                task_name=request.get('metadata', {}).get('name') or '重气扩散结果',
                scenario_id=str(field['scenario_id']),
                scenario_version=int(field['scenario_version']),
                region_id=region_id,
                region_version=region_version,
                source_xy_m=tuple(float(value) for value in field['source_xy_m']),
                evaluation_height_m=float(field['evaluation_height_m']),
                crs_definition=crs,
                layers=layers,
            )
            return result.validate_for(context)

        from contracts.m3_input import M3InputSnapshot

        snapshot = M3InputSnapshot.model_validate(request.get('inputs'))
        require_same_local_frame(snapshot.coordinate_system.model_dump(mode='json'), context.crs)
        region_id, region_version = self._region_identity(request)
        if (region_id, region_version) != (context.region_id, context.version):
            raise ValueError(
                f'结果绑定区域第{region_version}版，与当前地图区域第{context.version}版不一致。'
            )

        result_path = Path(self.runs.root) / task_id / 'result.json'
        envelope = json_data(result_path.read_bytes())
        require(set(envelope) == {'run_status', 'model_version', 'traceability', 'payload'},
                'contract_mismatch', '模块3结果封装字段不一致')
        require(envelope['run_status'] == 'succeeded', 'run_failed', '模块3结果未成功')
        native = _steady(envelope['payload'])
        require((native.snapshot_id, native.scenario_id, native.input_schema_version,
                 native.model_version, native.run_status) ==
                (snapshot.snapshot_id, snapshot.scenario_id, snapshot.input_schema_version,
                 request['model'], 'succeeded'),
                'identity_mismatch', '模块3结果与原输入身份不一致')

        layers = {}
        if 'H2S' in native.component_ids:
            index = native.component_ids.index('H2S')
            layers['h2s'] = ConcentrationGrid(
                'h2s', 'H₂S浓度云图', 'mg/m³', native.x_global_m, native.y_global_m,
                native.component_concentration_mg_m3[index], str(result_path),
                concentration_basis=(f'H₂S：读取原结果质量浓度（mg/m³），表示计算环境中的单位实际体积质量，'
                    f'不是标准状态浓度。原输入环境温度 {snapshot.ambient_temperature_k:g} K，'
                    f'绝对压力 {snapshot.ambient_pressure_pa:g} Pa；组分来自该结果的原输入快照。'),
            )
        from .gas_contours import gas_metadata
        factor, lfl, basis = gas_metadata(snapshot)
        layers['gas'] = ConcentrationGrid(
            'gas', '天然气浓度云图', 'kg/m³', native.x_global_m, native.y_global_m,
            native.mixture_concentration_kg_m3, str(result_path), factor, lfl, basis,
        )
        result = StaticDispersionResult(
            task_id=task_id,
            task_name=request.get('metadata', {}).get('name') or '已有扩散结果',
            scenario_id=snapshot.scenario_id,
            scenario_version=int(snapshot.scenario_version),
            region_id=region_id,
            region_version=region_version,
            source_xy_m=(float(snapshot.source_x_m), float(snapshot.source_y_m)),
            evaluation_height_m=float(snapshot.eval_height_m),
            crs_definition=snapshot.coordinate_system.model_dump(mode='json'),
            layers=layers,
        )
        return result.validate_for(context)


@dataclass(frozen=True)
class DynamicConcentrationFrame:
    """One exact saved time/height plane from the native transient result."""

    time_s: float
    height_m: float
    x_m: np.ndarray
    y_m: np.ndarray
    layers: dict[str, np.ndarray]

    def __post_init__(self):
        x = np.asarray(self.x_m, dtype=float)
        y = np.asarray(self.y_m, dtype=float)
        if x.ndim != 2 or x.shape != y.shape or min(x.shape) < 2:
            raise ValueError('动态结果网格形状不一致。')
        if not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
            raise ValueError('动态结果坐标包含无效值。')
        checked = {}
        for key, values in self.layers.items():
            array = np.asarray(values, dtype=float)
            if key not in ('h2s', 'gas') or array.shape != x.shape:
                raise ValueError('动态浓度矩阵与坐标网格不一致。')
            if np.any(np.isfinite(array) & (array < 0)):
                raise ValueError('动态浓度结果包含负值。')
            array.setflags(write=False)
            checked[key] = array
        if not checked:
            raise ValueError('动态结果没有可显示的浓度组分。')
        x.setflags(write=False); y.setflags(write=False)
        object.__setattr__(self, 'x_m', x); object.__setattr__(self, 'y_m', y)
        object.__setattr__(self, 'layers', checked)


@dataclass(frozen=True)
class ReceptorConcentrationSeries:
    receptor_id: str
    receptor_name: str
    x_m: float
    y_m: float
    height_m: float
    times_s: tuple[float, ...]
    layers: dict[str, np.ndarray]

    def __post_init__(self):
        if not self.receptor_id or not self.times_s or any(a >= b for a, b in zip(self.times_s, self.times_s[1:])):
            raise ValueError('监测点时间序列身份或时间顺序无效。')
        checked = {}
        for key, values in self.layers.items():
            array = np.asarray(values, dtype=float)
            if array.ndim != 1 or len(array) != len(self.times_s):
                raise ValueError('监测点浓度序列与原始时间不一致。')
            if np.any(np.isfinite(array) & (array < 0)):
                raise ValueError('监测点浓度序列包含负值。')
            array.setflags(write=False); checked[key] = array
        object.__setattr__(self, 'layers', checked)


@dataclass(frozen=True)
class DynamicDispersionResult:
    task_id: str
    task_name: str
    region_id: str
    region_version: int
    source_xy_m: tuple[float, float]
    crs_definition: dict
    units: dict[str, str]
    frames_by_height: dict[float, tuple[DynamicConcentrationFrame, ...]]
    receptors: tuple[ReceptorConcentrationSeries, ...]
    source_reference: str

    def validate_for(self, context):
        if (self.region_id, self.region_version) != (context.region_id, context.version):
            raise ValueError('动态结果与当前区域或版本不一致。')
        require_same_local_frame(self.crs_definition, context.crs)
        context.frame.local_to_display(*self.source_xy_m)
        for height, frames in self.frames_by_height.items():
            if not frames or any(frame.height_m != height for frame in frames):
                raise ValueError('动态结果显示高度与帧记录不一致。')
            times = tuple(frame.time_s for frame in frames)
            if any(a >= b for a, b in zip(times, times[1:])):
                raise ValueError('动态结果时间必须严格递增。')
            for frame in frames:
                context.frame.local_grid_to_display(frame.x_m, frame.y_m)
        return self

    def frames(self, height_m: float) -> tuple[DynamicConcentrationFrame, ...]:
        return self.frames_by_height[height_m]

    def maximum(self, layer_id: str) -> float:
        maxima = [float(np.nanmax(frame.layers[layer_id]))
                  for frames in self.frames_by_height.values() for frame in frames
                  if layer_id in frame.layers and np.any(np.isfinite(frame.layers[layer_id]))]
        return max(maxima, default=0.0)


class TrialM3DynamicResultProvider:
    """Read exact, already-saved transient results; never invoke module 3."""

    def __init__(self, runs):
        self.runs = runs
        self._cache = {}

    _region_identity = staticmethod(TrialM3StaticResultProvider._region_identity)

    def read_task(self, task_id: str, context) -> DynamicDispersionResult:
        cache_key = (task_id, context.region_id, context.version)
        if cache_key in self._cache:
            return self._cache[cache_key]
        request, state = self.runs.read(task_id)
        if request.get('kind') != 'm3' or request.get('model') != 'gaussian_transient_plume_v0.1':
            raise ValueError('所选任务不是可显示的动态扩散结果。')
        if state.get('status') != 'succeeded':
            labels = {'queued': '动态计算尚在等待', 'running': '动态计算正在进行',
                      'failed': '动态计算失败', 'interrupted': '动态计算上次未完成',
                      'unavailable': '动态结果文件校验失败'}
            raise ValueError(f'{labels.get(state.get("status"), "动态结果不可用")}：{state.get("message") or "状态未说明"}')

        from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
        from .result_index import json_data, require
        from .transient_integrity import read_native_collection
        from .trial_service import raw

        snapshot = GaussianTransientPlumeInputSnapshot.model_validate(request.get('inputs'))
        require_same_local_frame(snapshot.coordinate_system.model_dump(mode='json'), context.crs)
        region_id, region_version = self._region_identity(request)
        if (region_id, region_version) != (context.region_id, context.version):
            raise ValueError(f'动态结果绑定区域第{region_version}版，与当前地图区域第{context.version}版不一致。')
        result_path = Path(self.runs.root) / task_id / 'result.json'
        envelope = json_data(result_path.read_bytes())
        require(set(envelope) == {'run_status', 'model_version', 'traceability', 'payload'},
                'contract_mismatch', '模块3动态结果封装字段不一致')
        require(envelope['run_status'] == 'succeeded', 'run_failed', '模块3动态结果未成功')
        collection = read_native_collection(snapshot, raw(envelope['payload']))

        h2s_index = next((i for i, item in enumerate(snapshot.components)
                          if item.component_id == 'H2S'), None)
        frames_by_height = {}
        for height in snapshot.eval_heights_m:
            items = []
            for frame in collection.frames:
                if frame.evaluation_height_m != height:
                    continue
                layers = {'gas': frame.concentrations.mixture.kg_m3}
                if h2s_index is not None:
                    layers['h2s'] = frame.concentrations.components[h2s_index].concentration.mg_m3
                items.append(DynamicConcentrationFrame(
                    float(frame.output_time_s), float(height), frame.field.global_x_m,
                    frame.field.global_y_m, layers))
            frames_by_height[float(height)] = tuple(items)

        receptors = []
        for receptor in snapshot.fixed_receptors:
            records = [item for item in collection.receptor_time_series
                       if item.receptor_id == receptor.receptor_id]
            layers = {'gas': np.asarray([item.concentrations.mixture.kg_m3 for item in records], dtype=float)}
            if h2s_index is not None:
                layers['h2s'] = np.asarray([
                    item.concentrations.components[h2s_index].concentration.mg_m3 for item in records
                ], dtype=float)
            receptors.append(ReceptorConcentrationSeries(
                receptor.receptor_id, receptor.receptor_name or receptor.receptor_id,
                float(receptor.global_x_m), float(receptor.global_y_m),
                float(receptor.evaluation_height_m),
                tuple(float(item.output_time_s) for item in records), layers))
        result = DynamicDispersionResult(
            task_id, request.get('metadata', {}).get('name') or '已有动态扩散结果',
            region_id, region_version, (float(snapshot.source_x_m), float(snapshot.source_y_m)),
            snapshot.coordinate_system.model_dump(mode='json'),
            {'h2s': 'mg/m³', 'gas': 'kg/m³'}, frames_by_height, tuple(receptors), str(result_path))
        self._cache[cache_key] = result.validate_for(context)
        return self._cache[cache_key]
