"""B01/B02 central result validation at the controlled-run trust boundary.

No new physical formula or tolerance: state uses the existing exact classifier,
and unit/closure values must equal the existing deterministic conversion path.
The returned one-frame copy belongs to the exporter, never to its upstream caller.
"""
from dataclasses import fields, is_dataclass, replace
import copy
import math
import numpy as np
from common.grid import deterministic_grid_axis
from contracts.gaussian_transient_plume_input import NEAR_SOURCE_DISTANCE_M
from modules.module3_dispersion.kernel import transform_to_wind_coordinates
from .propagation import propagation_envelope, classify_propagation_state, exact_downwind
from .results import ValueStatus as VS, PropagationState as PS, ACTIVE_STATES, summarize_states
from .dynamic_results import NumericalResultError
from .component_conversion import convert_mixture_concentrations


def controlled_copy(value):
    if isinstance(value, np.ndarray):
        if value.dtype.hasobject:
            result = np.array(value, copy=True)
            result.setflags(write=False)
            return result
        result = np.frombuffer(value.tobytes(), dtype=value.dtype).reshape(value.shape)
        return result
    if is_dataclass(value):
        return replace(value, **{f.name: controlled_copy(getattr(value, f.name)) for f in fields(value)})
    if isinstance(value, dict):
        return {k: controlled_copy(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(controlled_copy(v) for v in value)
    return copy.deepcopy(value)


def _equal(a, b):
    if isinstance(b, np.ndarray):
        try:
            v = np.asarray(a)
            return v.shape == b.shape and np.array_equal(v, b, equal_nan=b.dtype.kind in 'fc')
        except (TypeError, ValueError):
            return False
    if is_dataclass(b):
        return type(a) is type(b) and all(_equal(getattr(a, f.name), getattr(b, f.name)) for f in fields(b))
    if isinstance(b, (tuple, list)):
        return type(a) is type(b) and len(a) == len(b) and all(_equal(x,y) for x,y in zip(a,b))
    if isinstance(b, dict):
        return type(a) is dict and a.keys() == b.keys() and all(_equal(a[k],b[k]) for k in b)
    return type(a) is type(b) and a == b


def _fail(field, message, t, h, species='mixture', x=None, y=None):
    raise NumericalResultError(field, message, time=t, height=h, species=species, x=x, y=y)


def validate_evaluation(data, result, t, h):
    """Validate point/field geometry and state, including exact source-plane NaN."""
    envelope = propagation_envelope(data, t)
    if hasattr(result, 'envelope') and result.envelope != envelope:
        _fail('envelope', '传播摘要与规范连续区域不一致',t,h)
    if hasattr(result, 'query_time_s') and result.query_time_s != t:
        _fail('query_time_s','点时刻不匹配',t,h)
    if result.evaluation_height_m != h:
        _fail('evaluation_height_m','评价高度不匹配',t,h)
    array_names = ('global_x_m','global_y_m','downwind_x_m','crosswind_y_m','mixture_kg_m3',
                   'propagation_state','value_status','near_source_warning','status_reason')
    arrays = {name:np.asarray(getattr(result,name), dtype=object if name in
              ('propagation_state','value_status','status_reason') else None)
              for name in array_names}
    shape = arrays['mixture_kg_m3'].shape
    if any(a.shape != shape for a in arrays.values()):
        _fail('shape','坐标/状态/浓度矩阵形状不一致',t,h)
    for name in array_names[:4]:
        if arrays[name].dtype.kind not in 'fiu' or not np.all(np.isfinite(arrays[name])):
            _fail(name,'坐标必须为有限实数',t,h)
    if arrays['near_source_warning'].dtype.kind != 'b':
        _fail('near_source_warning','附加掩码必须为布尔',t,h)
    if arrays['mixture_kg_m3'].dtype.kind not in 'fiu':
        _fail('mixture_kg_m3','浓度必须为实数数组，不接受类型强制转换',t,h)
    raw_x, raw_y, _ = transform_to_wind_coordinates(arrays['global_x_m'],arrays['global_y_m'],
        source_x_m=data.source_x_m,source_y_m=data.source_y_m,
        wind_x_m_s=data.wind_x_m_s,wind_y_m_s=data.wind_y_m_s)
    for idx in np.ndindex(shape):
        x,y = float(arrays['global_x_m'][idx]),float(arrays['global_y_m'][idx])
        def fail(field,message):_fail(field,message,t,h,x=x,y=y)
        expected, reason = classify_propagation_state(downwind_x_m=float(raw_x[idx]),
            envelope=envelope,snapshot=data,global_x_m=x,global_y_m=y)
        state,status = arrays['propagation_state'][idx],arrays['value_status'][idx]
        if type(state) is not PS or type(status) is not VS:
            fail('state','状态必须为受控枚举')
        if state is PS.NUMERICAL_ERROR or status is VS.CALCULATION_FAILED:
            fail('state','数值失败不得进入成功结果')
        if state is not expected or arrays['status_reason'][idx] != reason:
            fail('state','主状态或原因与原始坐标/时刻不一致')
        if arrays['downwind_x_m'][idx] != float(exact_downwind(data,x,y)) or arrays['crosswind_y_m'][idx] != raw_y[idx]:
            fail('coordinates','随风诊断坐标与原始坐标不一致')
        if bool(arrays['near_source_warning'][idx]) != bool(0 < raw_x[idx] < NEAR_SOURCE_DISTANCE_M):
            fail('near_source_warning','近源附加掩码不一致')
        value=float(arrays['mixture_kg_m3'][idx])
        if reason == 'source_plane':
            if not math.isnan(value) or status is not VS.NOT_COMPUTABLE:
                fail('mixture_kg_m3','源平面必须保持not_computable/NaN')
        elif not math.isfinite(value) or value < 0:
            fail('mixture_kg_m3','非源平面浓度必须有限非负')
        elif state in ACTIVE_STATES:
            if status is not (VS.NATURAL_UNDERFLOW if value == 0 else VS.COMPUTED):
                fail('value_status','活动值/自然下溢状态不一致')
        elif value != 0 or status is not VS.EXACT_ZERO:
            fail('mixture_kg_m3','传播确定零区必须为exact_zero/0')
    stats=summarize_states(arrays['propagation_state'],envelope=envelope)
    if stats['point_count'] != arrays['mixture_kg_m3'].size:
        _fail('state_counts','评价点数不一致',t,h)
    if hasattr(result,'state_counts'):
        expected_counts={'state_counts':stats['state_counts'],
            'finite_value_count':int(np.isfinite(arrays['mixture_kg_m3']).sum()),
            'nan_count':int(np.isnan(arrays['mixture_kg_m3']).sum()),
            'deterministic_zero_count':sum(v is VS.EXACT_ZERO for v in arrays['value_status'].flat),
            'natural_underflow_count':sum(v is VS.NATURAL_UNDERFLOW for v in arrays['value_status'].flat)}
        for name,value in expected_counts.items():
            if not _equal(getattr(result,name),value):_fail(name,'摘要计数与实际矩阵不一致',t,h)
    return stats


def validate_concentrations(data,result,actual,t,h):
    expected=convert_mixture_concentrations(data,mixture_kg_m3=result.mixture_kg_m3,
        value_status=result.value_status,output_time_s=t,evaluation_height_m=h,
        global_x_m=result.global_x_m,global_y_m=result.global_y_m)
    entries=[('mixture',actual.mixture,expected.mixture)]
    if len(actual.components)!=len(expected.components):_fail('components','组分集合不一致',t,h)
    for a,b in zip(actual.components,expected.components):
        if not _equal(a.component_id,b.component_id):_fail('components','组分ID或顺序不一致',t,h)
        entries.append((b.component_id,a.concentration,b.concentration))
    for species,a,b in entries:
        for unit in ('kg_m3','mg_m3','ppmv'):
            left,right=np.asarray(getattr(a,unit)),getattr(b,unit)
            if not _equal(left,right):
                x=y=None
                if left.shape==right.shape:
                    mask=~((left==right)|(np.isnan(left)&np.isnan(right)))
                    i=int(np.flatnonzero(mask)[0]);x=float(np.asarray(result.global_x_m).flat[i]);y=float(np.asarray(result.global_y_m).flat[i])
                _fail(unit,'浓度/NaN掩码或单位换算与已验证混合物不一致',t,h,species,x,y)
    if not _equal(actual,expected):
        _fail('closure','组分物性、闭合统计或追溯与确定性换算不一致',t,h)


def validated_frame(data,frame,t,hi):
    value=controlled_copy(frame)
    h=data.eval_heights_m[hi]
    if (type(value.output_time_s) not in (int,float) or value.output_time_s!=t
            or type(value.evaluation_height_index) is not int or value.evaluation_height_index!=hi
            or value.evaluation_height_m!=h):_fail('frame','帧时刻/原高度索引不匹配',t,h)
    validate_evaluation(data,value.field,t,h)
    # Bind coordinates to the requested grid, not merely to each other.
    x=deterministic_grid_axis(data.domain_x_min_m,data.domain_x_max_m,data.grid_dx_m).to_float64()
    y=deterministic_grid_axis(data.domain_y_min_m,data.domain_y_max_m,data.grid_dy_m).to_float64()
    if (value.field.global_x_m.shape!=(len(y),len(x))
            or not np.array_equal(value.field.global_x_m,np.broadcast_to(x,(len(y),len(x))))
            or not np.array_equal(value.field.global_y_m,np.broadcast_to(y[:,None],(len(y),len(x))))):
        _fail('grid','帧坐标不属于输入网格',t,h)
    validate_concentrations(data,value.field,value.concentrations,t,h)
    from .dynamic_runner import _frame_maxima
    expected=_frame_maxima(value.field,value.concentrations,output_time_s=t,height_index=hi)
    if not _equal(value.sampled_maxima,expected):_fail('sampled_maxima','最大值或代表位置与矩阵不一致',t,h)
    return value


def validated_receptor(data,record,t,receptor):
    value=controlled_copy(record);p=value.point;h=receptor.evaluation_height_m
    if (value.output_time_s!=t or value.receptor_id!=receptor.receptor_id
            or value.receptor_name!=receptor.receptor_name or p.global_x_m!=receptor.global_x_m
            or p.global_y_m!=receptor.global_y_m):_fail('receptor','受体身份/时刻/坐标不匹配',t,h)
    validate_evaluation(data,p,t,h)
    validate_concentrations(data,p,value.concentrations,t,h)
    return value


def validate_serialized_value(data,t,x,y,value,state=None,status=None):
    """Read-back value check with exact source-plane and propagation semantics."""
    envelope=propagation_envelope(data,t)
    expected,reason=classify_propagation_state(downwind_x_m=0.,envelope=envelope,
        snapshot=data,global_x_m=x,global_y_m=y)
    if state is not None and state != expected.value:
        _fail('serialized_state','回读状态与坐标和时刻不一致',t,None,x=x,y=y)
    if reason=='source_plane':
        valid=math.isnan(value) and (status is None or status==VS.NOT_COMPUTABLE.value)
    else:
        valid=math.isfinite(value) and value>=0
        if expected not in ACTIVE_STATES:
            valid=valid and value==0 and (status is None or status==VS.EXACT_ZERO.value)
        elif status is not None:
            valid=valid and status in (VS.COMPUTED.value,VS.NATURAL_UNDERFLOW.value)
    if not valid:_fail('serialized_value','回读浓度不符合NaN/确定零/活动状态规则',t,None,x=x,y=y)
    return expected
