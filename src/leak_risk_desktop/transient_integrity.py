"""P1-2B v0.1.1 read-only native JSON adapter, not a new physical contract.

Strictly decode the frozen result dataclasses, then reuse their controlled-run
validators. No solver, publisher, missing-value repair or nearest-frame lookup.
The existing {'nonfinite':'nan'} encoding is accepted only for concentrations;
the frozen validators decide whether its source-plane mask is legitimate.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import fields, is_dataclass
from enum import Enum
from functools import lru_cache
import math
import types
from typing import Any, Union, get_args, get_origin, get_type_hints

import numpy as np
from numpy.typing import NDArray
from common.grid import deterministic_grid_axis
from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot, validate_input, near_source_warning_for_point,
)
from modules.module3_dispersion.gaussian_transient_plume import dynamic_results as dr
from modules.module3_dispersion.gaussian_transient_plume.results import PropagationState, ValueStatus
from modules.module3_dispersion.gaussian_transient_plume.result_validation import validated_frame, validated_receptor
from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import iter_output_times
from modules.module3_dispersion.gaussian_transient_plume.dynamic_runner import _global_maxima, _receptor_maxima
from .scenario_workspace import loads
from .steady_run import encoded, reject

VERSION = 'ui_transient_integrity_v0.1.1'
_NAN_FIELDS = frozenset(('mixture_kg_m3', 'kg_m3', 'mg_m3', 'ppmv'))


def _bad(path: str, reason: str) -> None:
    reject('result_integrity_failed', path, '完整性检查未通过／不可查看：'+reason)


@lru_cache(maxsize=None)
def _hints(cls: type) -> dict:
    return get_type_hints(cls)


def _decode(value: Any, hint: Any, path: str, name: str = '') -> Any:
    """No coercion of strings/bools to numbers, no defaults for omitted fields."""
    origin, args = get_origin(hint), get_args(hint)
    if origin in (Union, types.UnionType):
        if value is None and type(None) in args:
            return None
        choices = [h for h in args if h is not type(None)]
        if len(choices) != 1:
            _bad(path, '不支持的结果联合类型')
        return _decode(value, choices[0], path, name)
    if isinstance(hint, type) and is_dataclass(hint):
        names = {f.name for f in fields(hint)}
        if type(value) is not dict or set(value) != names:
            _bad(path, f'{hint.__name__}字段缺失、额外或类型错误；要求{sorted(names)}')
        return hint(**{f.name: _decode(value[f.name], _hints(hint)[f.name], path+'.'+f.name, f.name) for f in fields(hint)})
    if origin is tuple:
        if type(value) is not list:
            _bad(path, '要求JSON数组')
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(v,args[0],f'{path}[{i}]',name) for i,v in enumerate(value))
        if len(value) != len(args):
            _bad(path, '固定长度元组不匹配')
        return tuple(_decode(v,h,f'{path}[{i}]',name) for i,(v,h) in enumerate(zip(value,args)))
    if origin is dict:
        if type(value) is not dict:
            _bad(path, '要求JSON对象')
        return {_decode(k,args[0],path,name):_decode(v,args[1],path+'.'+str(k),name) for k,v in value.items()}
    if origin in (np.ndarray, NDArray):
        scalar = args[0] if len(args) == 1 else get_args(args[1])[0]
        kind = bool if scalar is np.bool_ else float if scalar is np.float64 else {
            'propagation_state': PropagationState, 'value_status': ValueStatus, 'status_reason': str,
        }.get(name)
        if kind is None:
            _bad(path, '未登记的数组类型')
        raw = np.asarray(value, dtype=object)
        converted = [_decode(v,kind,f'{path}[{i}]',name) for i,v in enumerate(raw.flat)]
        result = np.empty(raw.shape, dtype=object if scalar is np.object_ else scalar)
        result.flat[:] = converted
        result.setflags(write=False)
        return result
    if isinstance(hint, type) and issubclass(hint, Enum):
        if type(value) is not str:
            _bad(path, '枚举要求字符串')
        try:
            return hint(value)
        except ValueError:
            _bad(path, '非法状态枚举')
    if hint is float:
        if type(value) is dict and value == {'nonfinite':'nan'} and name in _NAN_FIELDS:
            return math.nan
        if type(value) not in (float,int) or not math.isfinite(value):
            _bad(path, '要求有限数值；字符串、布尔和无依据非有限值禁止')
        return float(value)
    if hint in (int,bool,str):
        if type(value) is not hint:
            _bad(path, f'要求严格{hint.__name__}类型')
        return value
    _bad(path, f'未支持的结果字段类型 {hint}')


def validate_native_collection(snapshot: GaussianTransientPlumeInputSnapshot, raw: bytes) -> dict:
    """Validate all frames/receptors and summary against the submitted snapshot.

    Existing validators recompute geometry/state/units/summary, never dispersion
    concentrations. Return the original summary only after every gate passes.
    """
    data = GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    value = loads(raw.decode('utf-8'))
    try:
        collection = _decode(value, dr.DynamicRunCollection, 'result')
        times = tuple(iter_output_times(data)); heights = data.eval_heights_m
        nx = deterministic_grid_axis(data.domain_x_min_m,data.domain_x_max_m,data.grid_dx_m).count
        ny = deterministic_grid_axis(data.domain_y_min_m,data.domain_y_max_m,data.grid_dy_m).count
        if len(collection.frames) != len(times)*len(heights):
            _bad('result.frames', '帧集合与输入输出时间表和评价高度不一致')
        if len(collection.receptor_time_series) != len(times)*len(data.fixed_receptors):
            _bad('result.receptor_time_series', '输入声明的监测点记录缺失或多余')
        warnings = tuple(sorted(w.code for w in validate_input(data).warnings))
        states: Counter = Counter(); maxima=[]
        for i,frame in enumerate(collection.frames):
            t=times[i//len(heights)];hi=i%len(heights)
            try:
                validated_frame(data,frame,t,hi)
            except (ValueError,TypeError,ArithmeticError,IndexError) as exc:
                _bad(f'result.frames[{i}].'+getattr(exc,'issue',{}).get('field','payload'),str(exc))
            f=frame.field
            if (f.model_version,f.input_schema_version,f.warning_codes,f.confirmed_warning_codes) != (
                data.model_version,data.input_schema_version,warnings,data.confirmed_warning_codes):
                _bad(f'result.frames[{i}].field', '版本、警告及确认与输入不一致')
            # The frozen collector retains not_configured on each raw frame;
            # its collection summary alone records the successful run budget.
            if frame.resource_budget_status != dr.RESOURCE_BUDGET_STATUS:
                _bad(f'result.frames[{i}].resource_budget_status','原生帧资源状态不符')
            states.update(f.state_counts);maxima.extend(frame.sampled_maxima)
        for i,record in enumerate(collection.receptor_time_series):
            t=times[i//len(data.fixed_receptors)];receptor=data.fixed_receptors[i%len(data.fixed_receptors)]
            try:
                validated_receptor(data,record,t,receptor)
            except (ValueError,TypeError,ArithmeticError,IndexError) as exc:
                _bad(f'result.receptor_time_series[{i}].'+getattr(exc,'issue',{}).get('field','payload'),str(exc))
            p=record.point;near=near_source_warning_for_point(data,p.global_x_m,p.global_y_m)
            if (p.model_version,p.input_schema_version,p.confirmed_warning_codes,p.warning_codes) != (
                data.model_version,data.input_schema_version,data.confirmed_warning_codes,
                warnings+(() if near is None else (near.code,))):
                _bad(f'result.receptor_time_series[{i}].point','监测点版本或确认不一致')
        expected=dr.DynamicRunSummary(
            snapshot_id=data.snapshot_id,model_version=data.model_version,input_schema_version=data.input_schema_version,
            output_time_count=len(times),evaluation_height_count=len(heights),frame_count=len(collection.frames),
            grid_point_count=nx*ny,component_count=len(data.components),receptor_count=len(data.fixed_receptors),
            receptor_record_count=len(collection.receptor_time_series),
            total_nan_values=sum(f.field.nan_count for f in collection.frames),
            total_deterministic_zero_values=sum(f.field.deterministic_zero_count for f in collection.frames),
            total_natural_underflow_values=sum(f.field.natural_underflow_count for f in collection.frames),
            state_counts=tuple(sorted(states.items())),sampled_maxima=_global_maxima(tuple(maxima)),
            receptor_maxima=_receptor_maxima(collection.receptor_time_series),
            has_before_release_frame=any(t<data.release_start_time_s for t in times),
            has_release_active_frame=any(data.release_start_time_s<=t<data.release_end_time_s for t in times),
            has_after_release_frame=any(t>=data.release_end_time_s for t in times),
            warning_codes=warnings,confirmed_warning_codes=data.confirmed_warning_codes,resource_budget_status='pass')
        if encoded(expected) != encoded(collection.summary):
            _bad('result.summary', '摘要身份、计数、状态或最大值与输入/逐帧/监测点不一致')
    except (ValueError,TypeError,ArithmeticError,IndexError,KeyError) as exc:
        if getattr(exc,'code',None)=='result_integrity_failed':
            raise
        _bad('result',str(exc))
    return value['summary']


def read_native_collection(snapshot: GaussianTransientPlumeInputSnapshot, raw: bytes) -> dr.DynamicRunCollection:
    """Return the exact immutable native collection after the existing full gate.

    Module 6 is a read-only consumer.  Validation intentionally remains in the
    established gate above; this adapter only decodes the same bytes once more
    after they have passed every frame, receptor and summary check.
    """
    data = GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    validate_native_collection(data, raw)
    value = loads(raw.decode('utf-8'))
    return _decode(value, dr.DynamicRunCollection, 'result')
