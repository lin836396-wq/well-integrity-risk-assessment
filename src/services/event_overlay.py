"""Strict event-contribution contract. No consequence or ignition formulas.

Legacy results may still be viewed, but cannot enter this API without explicit
identity, frequency provenance, a factor ledger and a matching spatial frame.
Only identity grid mapping is supported in v1; mismatches fail closed.
"""
from common import feature_flags as features
from typing import Literal
import math
from pydantic import BaseModel, ConfigDict, Field, model_validator

Kind = Literal['weather','wind_direction','ignition_branch']

class Record(BaseModel):
    model_config=ConfigDict(extra='forbid', frozen=True, allow_inf_nan=False,str_strip_whitespace=True)

class ProbabilityFactor(Record):
    factor_id: str=Field(min_length=1)
    kind: Kind
    value: float=Field(ge=0,le=1)
    source_id: str=Field(min_length=1)

class FrequencyBasis(Record):
    frequency_a_inv: float=Field(ge=0)
    source_id: str=Field(min_length=1)
    initial_frequency_included: Literal[True]
    included: tuple[Kind,...]
    remaining: tuple[ProbabilityFactor,...]=()
    not_applicable: tuple[Kind,...]=()

    @model_validator(mode='after')
    def factor_partition(self):
        kinds=(*self.included,*(p.kind for p in self.remaining),*self.not_applicable)
        if len(kinds)!=len(set(kinds)):raise ValueError('频率因子重复计入：已包含、待乘及不适用字段必须互斥。')
        if set(kinds)!={'weather','wind_direction','ignition_branch'}:raise ValueError('缺少天气、风向或点火分支频率来源声明。')
        if len({p.factor_id for p in self.remaining})!=len(self.remaining):raise ValueError('概率因子ID重复。')
        return self

    def annual(self):
        return self.frequency_a_inv*math.prod(p.value for p in self.remaining)

class EventContribution(Record):
    schema_version: Literal['event_contribution_v1']='event_contribution_v1'
    project_id: str=Field(min_length=1)
    scenario_id: str=Field(min_length=1)
    result_id: str=Field(min_length=1)
    version: str=Field(min_length=1)
    frequency: FrequencyBasis
    crs: dict
    evaluation_height_m: float
    points: tuple[tuple[str,float,float],...]
    death_probabilities: tuple[float|None,...]
    fatalities_n: int|None=Field(default=None,ge=0,strict=True)
    fatalities_basis: str=Field(min_length=1)

    @model_validator(mode='after')
    def complete_grid(self):
        if not self.crs or not self.points:raise ValueError('缺少坐标系或网格。')
        if len(self.points)!=len(self.death_probabilities):raise ValueError('网格与死亡概率数量不一致。')
        if len({p[0] for p in self.points})!=len(self.points):raise ValueError('网格编号重复。')
        if any(v is not None and not 0<=v<=1 for v in self.death_probabilities):raise ValueError('死亡概率须在0至1之间，缺失保持null。')
        return self

def overlay_events(events):
    features.require_enabled('EVENT_OVERLAY')
    events=tuple(EventContribution.model_validate(e) for e in events)
    if not events:raise ValueError('请至少选择一个事件结果。')
    for key in ('result_id','scenario_id'):
        if len({getattr(e,key) for e in events})!=len(events):raise ValueError(f'重复选择：{key}。')
    first=events[0]
    for e in events[1:]:
        for key in ('project_id','crs','evaluation_height_m','points'):
            if getattr(e,key)!=getattr(first,key):raise ValueError(f'不兼容的{key}；仅允许完全对应的网格、坐标系和评价高度。')
    rates=[e.frequency.annual() for e in events]
    ir=[]
    for index,(pid,x,y) in enumerate(first.points):
        ps=[e.death_probabilities[index] for e in events]
        value=None if any(p is None for p in ps) else math.fsum(f*p for f,p in zip(rates,ps))
        ir.append(dict(point_id=pid,x_m=x,y_m=y,risk_a_inv=value))
    fn=None
    if all(e.fatalities_n is not None for e in events):
        # Event thresholds, not point values or images. Values between successive
        # thresholds follow the same Ni >= N rule; zero-fatality events add no tail.
        thresholds=sorted({1,*[e.fatalities_n for e in events if e.fatalities_n>0]})
        fn=[dict(n=n,f_a_inv=math.fsum(f for e,f in zip(events,rates) if e.fatalities_n>=n)) for n in thresholds]
    return dict(schema_version='event_overlay_v1',mapping_method='identity_exact_grid',
                individual_risk=ir,fn_curve=fn,events=[e.model_dump(mode='json') for e in events],
                frequencies_a_inv=rates,qualification='内部框架验证；真实场景须补齐资料并验收')
