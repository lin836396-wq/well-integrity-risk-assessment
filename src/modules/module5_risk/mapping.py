"""Read-only exact-coordinate / same-state bilinear scalar mapping.
No extrapolation, CRS transformation, nearest-height selection or consequence solving.
"""
import math
from pydantic import Field
from .contracts import Contract, ConsequenceDataset, GridDefinition, Real, RiskError, RiskPoint, Text


class MappedValue(Contract):
    value: Real | None
    value_status: Text
    source_state: Text
    source_value_keys: tuple[Text, ...]
    ln_value: Real | None = Field(default=None, exclude_if=lambda v: v is None)


def bilinear_intensity(corners, weights):
    value = math.fsum(v.value * w for v, w in zip(corners, weights))
    if value > 0:
        return value, 'valid', None
    if not any(v.ln_value is not None for v in corners):
        status = 'natural_underflow' if any(v.value_status == 'natural_underflow' for v in corners) else 'exact_zero'
        return value, status, None
    used = [(v, w) for v, w in zip(corners, weights) if w > 0]
    status = 'natural_underflow' if any(v.value_status == 'natural_underflow' or v.value > 0
                                        for v, _ in used) else 'exact_zero'
    if not any(v.ln_value is not None for v, _ in used):
        return value, status, None
    terms = []
    for v, weight in used:
        if v.value_status == 'exact_zero':
            continue
        if v.ln_value is None and v.value == 0:
            return value, status, None  # legacy underflow with no recoverable magnitude
        terms.append((math.log(v.value) if v.ln_value is None else v.ln_value) + math.log(weight))
    peak = max(terms)
    ln_value = peak + math.log(math.fsum(math.exp(t - peak) for t in terms))
    value = math.exp(ln_value)
    return (value, 'valid', None) if value > 0 else (0., 'natural_underflow', ln_value)


def map_value(dataset: ConsequenceDataset, target: RiskPoint, target_grid: GridDefinition, method: str) -> MappedValue:
    d=ConsequenceDataset.model_validate(dataset)
    target=RiskPoint.model_validate(target)
    target_grid=GridDefinition.model_validate(target_grid)
    if d.grid.crs_definition != target_grid.crs_definition:
        raise RiskError("coordinate_mismatch","crs_definition","Coordinate definitions differ; no implicit transform",entity_id=d.result_dataset_id,stage="mapping")
    if method not in ("identity","bilinear_valid"):
        raise RiskError("input_contract_error","mapping_method","Unsupported mapping method",stage="mapping")
    values={v.point_id:v for v in d.values}
    by_coord={p.coordinate:values.get(p.point_id) for p in d.grid.points}
    def unknown(state):
        return MappedValue(value=None,value_status="unknown",source_state=state,source_value_keys=())
    if target.coordinate in by_coord:
        v=by_coord[target.coordinate]
        if v is None: return unknown("missing_record")
        return MappedValue(value=v.value,value_status=v.value_status,source_state=v.source_state,ln_value=v.ln_value,source_value_keys=(f"{d.result_dataset_id}:{v.point_id}:{d.species_id}:{d.quantity}",))
    if method == "identity" or d.grid.support_type != "node": return unknown("outside_exact_support")
    x,y,z=target.coordinate
    points=[p for p in d.grid.points if p.evaluation_height_m==z]
    xs=sorted({p.global_x_m for p in points});ys=sorted({p.global_y_m for p in points})
    if not xs or not ys or x<xs[0] or x>xs[-1] or y<ys[0] or y>ys[-1]: return unknown("outside_coverage")
    # At an axis node choose an adjoining cell; no extrapolation beyond its edge.
    def bracket(axis,v):
        return next(((a,b) for a,b in zip(axis,axis[1:]) if a<=v<=b),None)
    xb,yb=bracket(xs,x),bracket(ys,y)
    if xb is None or yb is None:return unknown("insufficient_neighborhood")
    x0,x1=xb;y0,y1=yb
    corners=[by_coord.get((xx,yy,z)) for xx,yy in ((x0,y0),(x1,y0),(x0,y1),(x1,y1))]
    if any(v is None or v.value is None for v in corners):return unknown("unknown_neighbor")
    if len({v.source_state for v in corners})!=1:return unknown("state_discontinuity")
    a=(x-x0)/(x1-x0);b=(y-y0)/(y1-y0)
    result,status,ln_value=bilinear_intensity(corners,((1-a)*(1-b),a*(1-b),(1-a)*b,a*b))
    if not math.isfinite(result):raise RiskError("numerical_error","mapping","Bilinear result non-finite",stage="mapping")
    return MappedValue(value=result,value_status=status,ln_value=ln_value,source_state=corners[0].source_state,source_value_keys=tuple(f"{d.result_dataset_id}:{v.point_id}:{d.species_id}:{d.quantity}" for v in corners))
