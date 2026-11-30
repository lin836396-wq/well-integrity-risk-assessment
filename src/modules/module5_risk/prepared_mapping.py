"""Per-request index for the existing exact/same-state bilinear mapping rule.

No global cache, new interpolation rule, height substitution or extrapolation.
"""
from bisect import bisect_left
import math
from .contracts import ConsequenceDataset, GridDefinition, RiskError
from .mapping import MappedValue, bilinear_intensity


class PreparedMapper:
    def __init__(self, dataset, grid, method):
        self.d=ConsequenceDataset.model_validate(dataset)
        grid=GridDefinition.model_validate(grid)
        from .local_frame import same_frame
        if not same_frame(self.d.grid.crs_definition,grid.crs_definition):
            raise RiskError('coordinate_mismatch','crs_definition','后果与风险网格坐标不一致。')
        if method not in ('identity','bilinear_valid'):raise ValueError('不支持的后果映射方法。')
        self.method=method
        values={v.point_id:v for v in self.d.values}
        self.by_coord={p.coordinate:values.get(p.point_id) for p in self.d.grid.points}
        axes={}
        for p in self.d.grid.points:
            x,y,z=p.coordinate
            xs,ys=axes.setdefault(z,(set(),set()));xs.add(x);ys.add(y)
        self.axes={z:(sorted(xs),sorted(ys)) for z,(xs,ys) in axes.items()}

    def map(self,target):
        d=self.d
        def unknown(reason):return MappedValue(value=None,value_status='unknown',source_state=reason,source_value_keys=())
        def key(v):return f'{d.result_dataset_id}:{v.point_id}:{d.species_id}:{d.quantity}'
        xyz=target.coordinate
        if xyz in self.by_coord:
            v=self.by_coord[xyz]
            return unknown('missing_record') if v is None else MappedValue(value=v.value,value_status=v.value_status,source_state=v.source_state,ln_value=v.ln_value,source_value_keys=(key(v),))
        if self.method=='identity' or d.grid.support_type!='node':return unknown('outside_exact_support')
        x,y,z=xyz;xs,ys=self.axes.get(z,([],[]))
        if not xs or not ys or x<xs[0] or x>xs[-1] or y<ys[0] or y>ys[-1]:return unknown('outside_coverage')
        def bracket(axis,v):
            if len(axis)<2:return None
            i=max(0,bisect_left(axis,v)-1)
            return axis[i],axis[i+1]
        xb,yb=bracket(xs,x),bracket(ys,y)
        if xb is None or yb is None:return unknown('insufficient_neighborhood')
        x0,x1=xb;y0,y1=yb
        corners=[self.by_coord.get((xx,yy,z)) for xx,yy in ((x0,y0),(x1,y0),(x0,y1),(x1,y1))]
        if any(v is None or v.value is None for v in corners):return unknown('unknown_neighbor')
        if len({v.source_state for v in corners})!=1:return unknown('state_discontinuity')
        a=(x-x0)/(x1-x0);b=(y-y0)/(y1-y0)
        value,status,ln_value=bilinear_intensity(corners,((1-a)*(1-b),a*(1-b),(1-a)*b,a*b))
        if not math.isfinite(value):raise RiskError('numerical_error','mapping','后果映射产生非有限值。')
        return MappedValue(value=value,value_status=status,ln_value=ln_value,source_state=corners[0].source_state,source_value_keys=tuple(key(v) for v in corners))
