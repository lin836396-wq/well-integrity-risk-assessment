"""Explicit whole-stream fuel data; no binary surrogate or inferred heat values.

Molar masses match M1 property library v0.1. Stoichiometry assumes complete
combustion to CO2, H2O and SO2 in air (oxygen mole fraction 0.21).
This data adapter does not validate empirical fire correlations for new fuels.
"""
import math
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator, field_validator

VERSION = 'whole_stream_fuel_v1'
MOLAR_MASS = {'C1':16.0425,'C2':30.069,'C3':44.0956,'iC4':58.1222,'nC4':58.1222,
              'iC5':72.1488,'nC5':72.1488,'nC6':86.1754,'H2S':34.081,'H2':2.01588,
              'CO2':44.0095,'N2':28.0134,'He':4.002602,'H2O':18.01528}
OXYGEN_DEMAND = {'C1':2.,'C2':3.5,'C3':5.,'iC4':6.5,'nC4':6.5,'iC5':8.,'nC5':8.,
                 'nC6':9.5,'H2S':1.5,'H2':.5,'CO2':0.,'N2':0.,'He':0.,'H2O':0.}
TEXT = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1)]
LIMITATION = ('完整气质仅用于物料追溯、平均摩尔质量和理论耗氧量；燃烧热、辐射分数、火焰温度等须按整股物料另行给定。'
              '沿用经验火灾公式作工程筛查，未完成各气质的实验适用性验证。')


def properties(percent):
    if not isinstance(percent,dict) or not percent:
        raise ValueError('天然气组成不存在。')
    for code,value in percent.items():
        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=100:
            raise ValueError(f'组分 {code} 必须为0～100之间的有限数值。')
    if abs(math.fsum(percent.values())-100)>1e-8:
        raise ValueError('完整组成必须合计100 mol%，不能删除组分或自动归一化。')
    if percent.get('O2',0)>0:
        raise ValueError('含O₂的预混氧化剂物料尚未验证，不能把O₂作为惰性气体进行火灾计算。')
    unsupported=[k for k,v in percent.items() if v>0 and k not in MOLAR_MASS]
    if unsupported:
        raise ValueError('尚未支持组分 '+ '、'.join(unsupported)+'；C6+平均摩尔质量不能确定完全燃烧反应和可燃限。')
    oxygen=math.fsum(v/100*OXYGEN_DEMAND.get(k,0.) for k,v in percent.items())
    if oxygen<=0:raise ValueError('组成中没有可燃组分。')
    mw=math.fsum(v/100*MOLAR_MASS.get(k,0.) for k,v in percent.items())
    return dict(molar_mass_g_mol=mw,oxygen_demand_mol_per_mol_fuel=oxygen,
                fuel_molar_coefficient=1/(1+oxygen/.21))


class FuelComposition(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,revalidate_instances='always')
    method_version: Literal['whole_stream_fuel_v1']=VERSION
    composition_id: TEXT
    composition_version: StrictInt=Field(gt=0)
    composition_sha256: Annotated[str,StringConstraints(pattern=r'^[0-9a-f]{64}$')]
    composition_name: TEXT
    workspace_id: TEXT
    region_id: TEXT
    region_version: StrictInt=Field(gt=0)
    station_ids: tuple[TEXT,...]=Field(min_length=1)
    adopted_mol_percent: dict[str,float]

    @field_validator('adopted_mol_percent',mode='before')
    @classmethod
    def validate_composition(cls,value):
        properties(value)
        return value

    @model_validator(mode='after')
    def unique_stations(self):
        if len(set(self.station_ids))!=len(self.station_ids):raise ValueError('井站ID重复。')
        return self

    def properties(self):
        return properties(self.adopted_mol_percent)
