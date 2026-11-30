"""Read saved VCE nodes only; never evaluate TNO pressure or infer from radii."""
import math
from types import SimpleNamespace
import numpy as np
from .concentration_hover import number_text, NOT_PROVIDED, NO_BASIS, OUTSIDE, INVALID
from .m6_result_layers import _steady_rectilinear_axes, sample_prepared_grid


class VceQuery:
    def __init__(self, field=None, snapshot=None, native=None):
        self.field = field
        self.grid = None
        self.factor = None
        self.domain = None
        self.reason = NOT_PROVIDED
        if field is None:
            return
        publication = field.get('publication', {})
        dataset = publication.get('dataset')
        if dataset is not None:
            if (dataset.get('quantity') != 'overpressure' or
                    dataset.get('physical_definition') != 'positive_phase_peak_side_on_overpressure'):
                self.reason = INVALID
                return
            unit = dataset.get('unit')
            values = [row.get('value') for row in dataset.get('values', [])]
            if not values:
                return
        elif (field.get('kind') == 'partial_display_only' and
              field.get('quantity') == 'positive_phase_peak_side_on_gauge_overpressure_kpa'):
            unit = 'kPa'
            values = field.get('values_kpa')
            if values is None:
                return
        else:
            return
        # These are the only pressure units supported by the existing VCE
        # field contract. Absolute pressure is rejected above, never offset.
        self.factor = {'Pa': .001, 'kPa': 1.}.get(unit)
        x, y = np.asarray(field.get('x_m'), dtype=float), np.asarray(field.get('y_m'), dtype=float)
        values = np.ma.asarray(values, dtype=float).filled(np.nan)
        if (x.ndim != 1 or y.ndim != 1 or min(x.size, y.size) < 2 or
                values.size != x.size*y.size or not np.all(np.isfinite(x)) or not np.all(np.isfinite(y))):
            self.reason = INVALID
            return
        xx, yy = np.meshgrid(x, y)
        self.grid, _ = _steady_rectilinear_axes(SimpleNamespace(x_m=xx, y_m=yy, values=values.reshape(y.size, x.size)))
        self.reason = INVALID
        if snapshot is not None and native is not None:
            # Read the frozen curve's domain endpoints only, not its pressure
            # evaluator. This excludes a near-field hole even between valid nodes.
            from modules.module4_fire_explosion.tno import load_formal_tno_dataset
            dataset = load_formal_tno_dataset()
            if dataset.version != native.tno_dataset_version:
                raise ValueError('VCE场的TNO版本与适用范围资料不一致，不能查询。')
            curve = next(c for c in dataset.curves if c.r0 == native.r0)
            self.domain = (snapshot.source_x_m, snapshot.source_y_m,
                           curve.points[0].rbar*native.sachs_length_scale_m,
                           curve.points[-1].rbar*native.sachs_length_scale_m)

    def value_text(self, x, y):
        if self.grid is None:
            return self.reason
        xa, ya, _ = self.grid
        if not math.isfinite(x) or not math.isfinite(y):
            return INVALID
        if not (xa[0] <= x <= xa[-1] and ya[0] <= y <= ya[-1]):
            return OUTSIDE
        value, _, interpolated = sample_prepared_grid(self.grid, x, y)
        if value is None:
            return INVALID
        if self.domain is not None:
            cx, cy, minimum, maximum = self.domain
            radius = math.hypot(x-cx, y-cy)
            if not minimum <= radius <= maximum:
                return INVALID
            if interpolated:
                ix = min(max(int(np.searchsorted(xa, x, side='right')-1), 0), len(xa)-2)
                iy = min(max(int(np.searchsorted(ya, y, side='right')-1), 0), len(ya)-2)
                # Only the interpolation support rectangle matters. At an exact
                # grid line its width/height collapses to that line.
                left, right = (x, x) if x in (xa[ix], xa[ix+1]) else (xa[ix], xa[ix+1])
                bottom, top = (y, y) if y in (ya[iy], ya[iy+1]) else (ya[iy], ya[iy+1])
                near = math.hypot(max(left-cx, 0, cx-right), max(bottom-cy, 0, cy-top))
                far = max(math.hypot(a-cx, b-cy) for a in (left, right) for b in (bottom, top))
                if near < minimum or far > maximum:
                    return INVALID
        if self.factor is None:
            return NO_BASIS
        return number_text(value*self.factor)+' kPa'+('（插值）' if interpolated else '')

    def text(self, x, y):
        return 'VCE超压\n峰值超压：'+self.value_text(x, y)

    def details(self):
        return ('VCE查询：当前选中原结果的0 m地面采样场；正相峰值侧向表超压，非绝对压力、反射超压或瞬时压力。'
                'Pa原值除以1000显示为kPa，原kPa不重复换算；不扣除大气压。'
                '节点直接读取，其间按有效相邻节点双线性插值；不跨TNO近场空洞、不外推。'
                '未保存二维场的结果不提供任意位置超压。')
