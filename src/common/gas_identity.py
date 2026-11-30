"""Read-only physical identity checks; never normalise or rewrite historical input."""
from dataclasses import dataclass, asdict
import hashlib
import json
import math

PERCENT_ATOL = 1e-8  # mol%, absolute only; no broad relative tolerance.
MOLAR_MASS_ATOL = 1e-12  # kg/mol
TOTAL_ATOL = 1e-6  # mol%; reject incomplete vectors rather than scale to 100.
ALIASES = {'C1':'CH4','CH4':'CH4','C2H6':'C2','C3H8':'C3',
           'i-C4':'iC4','n-C4':'nC4','i-C5':'iC5','n-C5':'nC5',
           'n-C6':'nC6','C6plus':'C6+','C6_PLUS':'C6+'}
CODES = ('CH4','C2','C3','iC4','nC4','iC5','nC5','nC6','C6+','H2S','CO2','N2','O2','H2','He','H2O')
NAMES = {'CH4':'CH₄','H2S':'H₂S','CO2':'CO₂','N2':'N₂','H2':'H₂','H2O':'H₂O'}


class CompositionUnavailable(ValueError):
    pass


def finite(value, name):
    if isinstance(value,bool) or value is None:
        raise CompositionUnavailable(name+'缺少有效数值')
    try:value=float(value)
    except (TypeError,ValueError):raise CompositionUnavailable(name+'不是有效数值')
    if not math.isfinite(value):raise CompositionUnavailable(name+'不是有限数值')
    return value


def canonical_components(rows, *, unit='mol/mol'):
    """Explicit units only. Merge code aliases; omit zero terms only after validation.

    A complete M3 vector is the comparison authority. Names, order, timestamps,
    IDs and annotations do not establish physical equality. C6+ is not nC6.
    """
    if not isinstance(rows,(list,tuple)) or not rows:
        raise CompositionUnavailable('未保存完整天然气组成')
    if unit not in ('mol/mol','mol%'):
        raise CompositionUnavailable('未知组成单位，不能按数值大小猜测')
    values={};masses={}
    field='mole_fraction' if unit=='mol/mol' else 'mol_percent'
    for row in rows:
        code=row.get('component_id')
        if not isinstance(code,str) or not code.strip():raise CompositionUnavailable('缺少稳定组分代码')
        code=ALIASES.get(code.strip(),code.strip())
        if code not in CODES:raise CompositionUnavailable('未知组分代码：'+code)
        percent=finite(row.get(field),code)*(100 if unit=='mol/mol' else 1)
        if percent<0 or percent>100:raise CompositionUnavailable(code+'超出0～100 mol%')
        if percent==0:continue
        mass=finite(row.get('molar_mass_kg_mol'),code+'摩尔质量')
        if mass<=0:raise CompositionUnavailable(code+'摩尔质量必须为正数')
        if code in masses and abs(masses[code]-mass)>MOLAR_MASS_ATOL:
            raise CompositionUnavailable(code+'别名对应不同摩尔质量')
        masses[code]=mass;values.setdefault(code,[]).append(percent)
    total=math.fsum(math.fsum(v) for v in values.values())
    if abs(total-100)>TOTAL_ATOL:raise CompositionUnavailable(f'组成合计{total:.12g} mol%，不能证明完整性；不会自动归一化')
    return {'unit':'mol%','total_before_normalisation':total,'normalisation':'none',
            'components':[dict(component_id=k,mol_percent=math.fsum(values[k]),molar_mass_kg_mol=masses[k]) for k in sorted(values)]}


def fingerprint(canonical):
    # Quantisation is for content addressing only; tolerant equality remains authoritative.
    physical=[(r['component_id'],round(r['mol_percent'],8),round(r['molar_mass_kg_mol'],12)) for r in canonical['components'] if r['mol_percent']>0]
    return hashlib.sha256(json.dumps(physical,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


@dataclass
class Compatibility:
    status: str
    reason: str = ''
    differences: tuple = ()
    current: dict | None = None
    historical: dict | None = None
    provenance: str = '由历史计算输入核对'

    @property
    def label(self):
        return {'compatible':'与当前资料一致','mismatch':'历史结果｜采用旧组分','unverifiable':'无法确认组分一致'}[self.status]

    @property
    def message(self):
        if self.status=='compatible':return self.provenance+'；与当前资料一致。'
        if self.status=='mismatch':
            return '所选扩散结果采用旧版天然气组成。请使用当前基础数据重新计算稳态扩散后，再进行VCE计算。\n'+'；'.join(self.differences)+'。\n请在场景设置中重新采用当前气质、保存并准备计算输入，再计算稳态扩散。'
        return '该历史扩散结果未保存完整或可核验的天然气组成，无法确认与当前资料一致。请使用当前资料重新计算稳态扩散。\n'+self.reason

    def as_dict(self):return asdict(self)


class GasCompatibilityError(ValueError):
    def __init__(self, comparison):
        self.comparison=comparison
        super().__init__(comparison.message)


def compare_components(current, historical, *, current_unit='mol/mol', historical_unit='mol/mol'):
    try:a=canonical_components(current,unit=current_unit)
    except (ValueError,TypeError,KeyError,AttributeError) as e:
        return Compatibility('unverifiable','当前资料无法核验：'+str(e))
    try:b=canonical_components(historical,unit=historical_unit)
    except (ValueError,TypeError,KeyError,AttributeError) as e:
        return Compatibility('unverifiable','历史输入无法核验：'+str(e),current=a)
    left={r['component_id']:r for r in a['components']};right={r['component_id']:r for r in b['components']};diff=[]
    for code in sorted(left.keys()|right.keys()):
        x=left.get(code,{}).get('mol_percent',0);y=right.get(code,{}).get('mol_percent',0)
        label=NAMES.get(code,code)
        if abs(x-y)>PERCENT_ATOL:diff.append(f'{label}：当前{x:.12g} mol%，扩散结果{y:.12g} mol%')
        if code in left and code in right:
            m=left[code]['molar_mass_kg_mol'];n=right[code]['molar_mass_kg_mol']
            if abs(m-n)>MOLAR_MASS_ATOL:diff.append(f'{label}摩尔质量：当前{m:.12g} kg/mol，扩散结果{n:.12g} kg/mol')
    return Compatibility('mismatch' if diff else 'compatible',differences=tuple(diff),current=a,historical=b)

