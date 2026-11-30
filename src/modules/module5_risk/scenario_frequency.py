"""Explicit V1.4 accident branches; shared by editor and request assembly.

No meteorological default and no decomposition of legacy joint probabilities.
The entered weather/direction factors describe the selected joint weather leaf,
not a second weight applied to the consequence dataset.
"""
import math

POLICY = 'explicit_accident_branch_v1.4_toxic_no_delay_20261017'
TOXIC_POLICY = 'steady_gaussian_h2s_no_immediate_no_delayed_v1'
CONDITIONAL_DELAY = 'conditional_delayed_probability'
BRANCH_NOTE = '采用未立即点火且未延迟点火分支，联合频率由上述五项参数自动计算。延迟点火概率指在未立即点火条件下发生延迟点火的概率。'


def exposure_seconds(value):
    seconds = number(value, 'exposure_s')
    if seconds > 1800:
        raise ValueError('H₂S暴露时间不能超过30 min，请修改后再计算。')
    if seconds <= 0:
        raise ValueError('H₂S暴露时间必须大于0 min。')
    return seconds


LABELS = dict(frequency='初始事故频率', weather_probability='天气概率',
              wind_probability='风向概率', immediate_probability='立即点火概率',
              conditional_delayed_probability='延迟点火概率', delayed_probability='延迟点火概率', exposure_s='暴露时间')


def fields(kind):
    if kind not in ('vce', 'jet_fire', 'fireball', 'toxic_dispersion'):
        raise ValueError('事故类型不支持，请核对后果来源。')
    keys = ['frequency', 'weather_probability', 'wind_probability', 'immediate_probability']
    if kind == 'vce':
        keys.append('delayed_probability')
    if kind == 'toxic_dispersion':
        keys.append(CONDITIONAL_DELAY)
    return keys


def number(value, key, probability=False):
    title = LABELS[key]
    if value is None or isinstance(value, bool) or str(value).strip() == '':
        raise ValueError(title + '：未填写，请到事故场景与频率填写。')
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(title + '：请填写有效数值。') from None
    if not math.isfinite(result) or result < 0 or (probability and result > 1):
        raise ValueError(title + ('：必须为0～1之间的有限数。' if probability else '：必须为有限非负数。'))
    return result


def evaluate(row, kind=None):
    kind = kind or row['kind']
    values = {}; errors = []
    for key in fields(kind):
        try:
            values[key] = number(row.get(key), key, key != 'frequency')
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        raise ValueError('；'.join(errors))
    p = values['immediate_probability']
    if kind == 'vce':
        branch = (1-p)*values['delayed_probability']
    elif kind == 'toxic_dispersion':
        branch = (1-p)*(1-values[CONDITIONAL_DELAY])
    else:
        branch = p
    probability = values['weather_probability']*values['wind_probability']*branch
    return values, probability, values['frequency']*probability
