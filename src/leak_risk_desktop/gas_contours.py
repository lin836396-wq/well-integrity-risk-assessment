"""Display-only total-gas volume units and low-concentration contour policy.

No solver invocation, source mutation, extrapolation or current M1 lookup.
"""
import math
import numpy as np

DEFAULT_GAS_COUNT = 4
GAS_LEVEL_PRIORITY = (1., 3., 5., 7., .5, 2., .1, .3, .7, 10., .03, .01)


def volume_factor(unit, snapshot=None):
    """Multiply native TOTAL mixture values by this factor to obtain vol%."""
    if unit in ('vol%', 'vol %', '%'): return 1.
    if unit == 'ppmv': return 1e-4
    if unit in ('volume_fraction', 'mole_fraction', '体积分数', '摩尔分数'): return 100.
    if unit not in ('kg/m³', 'kg/m3', 'mg/m³', 'mg/m3'):
        raise ValueError('天然气浓度单位未确认，不能显示体积百分数。')
    if snapshot is None:
        raise ValueError('缺少原结果组成、温度或绝对压力快照，不能换算体积浓度。')
    from modules.module4_fire_explosion.vce import mass_concentration_to_volume_percent
    mass = math.fsum(c.mole_fraction*c.molar_mass_kg_mol for c in snapshot.components)
    return mass_concentration_to_volume_percent(
        1e-6 if unit.startswith('mg/') else 1., snapshot.ambient_temperature_k,
        mass, snapshot.ambient_pressure_pa)


def gas_metadata(snapshot):
    from services.flammable_volume import calculate_ch4_h2s_mixture_limits, M3VceLinkError
    factor = volume_factor('kg/m³', snapshot)
    basis = (f'总体积浓度：按原输入快照 {snapshot.snapshot_id} 的组成、'
             f'{snapshot.ambient_temperature_k:g} K、{snapshot.ambient_pressure_pa:g} Pa绝压换算；'
             'Cvol%=100×Ckg/m³×R×T/(M×P)。')
    try:
        limits = calculate_ch4_h2s_mixture_limits(snapshot.components)
        lfl = limits.lfl_vol_percent
        basis += f' LFL={lfl:.6g} vol%，{limits.method}；{limits.source_summary}'
    except M3VceLinkError:
        lfl = None
        basis += ' 当前组成不受已有混合可燃限函数支持，未绘制LFL。'
    return factor, lfl, basis


def gas_levels(values, count=DEFAULT_GAS_COUNT):
    valid = np.ma.masked_invalid(values).compressed()
    if not valid.size: return np.array([])
    low, high = float(valid.min()), float(valid.max())
    if high <= low or high <= 0: return np.array([])
    count = max(3, min(12, int(count)))
    if high < 1 and count != DEFAULT_GAS_COUNT:
        # Explicit count adjustment permits sub-1% levels; never extrapolate.
        scale = 10. ** math.floor(math.log10(high))
        candidates = tuple(v*scale for v in (.1,.3,.5,.7,1,2,3,5,7,.03,.05,.07))
    else:
        candidates = (1., 3., 7.) if count == 3 else GAS_LEVEL_PRIORITY
    return np.array(sorted(v for v in candidates[:count] if low < v < high))


def display_data(layer):
    """Return the unit-converted field used only by gas contours/LFL."""
    if layer.layer_id == 'gas' and layer.volume_percent_factor is not None:
        return layer.volume_percent_values, 'vol%', True
    return layer.values, layer.unit, False


def cloud_data(layer):
    """Preserve the verified pre-V0.5.40 cloud source, unit and colour scale."""
    return layer.values, layer.unit


def gas_conversion_warning(layer, task_id=''):
    """Explain an invalid derived volume peak without clipping source data."""
    if layer.layer_id != 'gas' or layer.volume_percent_factor is None:
        return ''
    native = np.ma.masked_invalid(layer.values).compressed()
    converted = np.ma.masked_invalid(layer.volume_percent_values).compressed()
    if not native.size or not converted.size or float(converted.max()) <= 100.:
        return ''
    identity = f'结果 {task_id[:8]}' if task_id else '当前结果'
    return (f'数据提示：{identity}的天然气总浓度峰值 {float(native.max()):.4g} {layer.unit}，'
            f'按输入快照换算为 {float(converted.max()):.4g} vol%，超过100 vol%。'
            '云图保留原始结果单位和原色标；1～7 vol%及LFL仅用于低浓度等值线。'
            '请核查上游近源浓度。')


def gas_notice(values, count, lfl):
    finite = np.ma.masked_invalid(values).compressed()
    if not finite.size: return '当前无有效天然气浓度。'
    text = '天然气总体积浓度；LFL为独立工程估计线。' if lfl else '天然气总体积浓度；当前组成无可用LFL。'
    if finite.max() < 1:
        text = '当前有效浓度范围低于默认等值线下限1 vol%；可调整条数查看更低浓度。'
    return text
