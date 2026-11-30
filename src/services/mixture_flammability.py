"""Versioned desktop screening extension; frozen binary calculation is unchanged.

Limits use original (whole released gas) mole fractions, not a renormalized
CH4/H2S surrogate. Inerts dilute concentration but their thermal/kinetic
extinction effects are NOT represented. This is an explicitly labelled
engineering screening estimate, not an inerting or process-safety criterion.
"""
import math
from dataclasses import asdict
from contracts.m3_input import GasComponent, MOLE_FRACTION_TOLERANCE
from .flammable_volume import (M3VceLinkError, MixtureFlammabilityLimits,
                              calculate_ch4_h2s_mixture_limits)

VERSION = 'natural_gas_lc_dilution_screening_v2'
METHOD = 'Le Chatelier whole-gas dilution screening; no inert extinction correction'
LIMITATION = ('多组分可燃限为简化工程筛查估算：保留全气体组成，惰性组分仅计入摩尔质量和浓度稀释；'
              '未模拟CO₂/N₂/He的热容、化学抑燃、极限氧浓度及温压对可燃限的影响。'
              'UFL同样为估算；不用于惰化判定，不代表实测可燃包络或工程批准结果。')
# Values are vol% in air; keys are stable M3 component IDs, never display names.
DATA = {
    'CH4': (5., 15., 'legacy CH4/H2S dataset: CDC/ATSDR Landfill Gas Primer table 3-1'),
    'H2S': (4., 44., 'https://www.cdc.gov/niosh/npg/npgd0337.html'),
    'C2': (3., 12.5, 'https://www.inchem.org/documents/icsc/icsc/eics0266.htm'),
    'H2': (4., 75., 'https://www.ilo.org/dyn/icsc/showcard.display?p_card_id=0001&p_lang=en'),
    'IC4': (1.6, 8.4, 'https://www.osha.gov/chemicaldata/577'),
    'NC4': (1.6, 8.4, 'https://www.cdc.gov/niosh/npg/npgd0068.html'),
    'C3': (2.1, 9.5, 'https://www.cdc.gov/niosh/npg/npgd0524.html'),
    'IC5': (1.4, 7.6, 'https://www.inchem.org/documents/icsc/icsc/eics1153.htm'),
    'NC5': (1.5, 7.8, 'https://www.cdc.gov/niosh/npg/npgd0486.html'),
    'NC6': (1.1, 7.5, 'https://www.cdc.gov/niosh/npg/npgd0322.html'),
}
INERTS = frozenset(('CO2', 'N2', 'HE'))
MIXING_SOURCE = 'https://www.aiche.org/sites/default/files/docs/book-pages/chef_manual_v1.1.pdf'


def mixture_limits(components):
    items = tuple(components)
    if not items or any(type(c) is not GasComponent for c in items):
        raise M3VceLinkError('input_contract_error', 'components', '天然气组成必须为完整GasComponent记录。')
    ids = [c.component_id.upper() for c in items]
    if len(set(ids)) != len(ids):
        raise M3VceLinkError('composition_error', 'components', '天然气组成存在重复稳定组分ID，不能计算可燃限。')
    if any(isinstance(c.mole_fraction, bool) or not isinstance(c.mole_fraction, (int,float))
           or not math.isfinite(c.mole_fraction) or c.mole_fraction < 0 for c in items):
        raise M3VceLinkError('composition_error', 'components', '组分摩尔分数必须为有限非负数。')
    if abs(math.fsum(c.mole_fraction for c in items)-1) > MOLE_FRACTION_TOLERANCE:
        raise M3VceLinkError('composition_error', 'components', '天然气摩尔分数合计必须为1，不能自动归一化或丢弃组分。')
    # Byte/numerical compatibility for existing two-component projects.
    if set(ids) == {'CH4','H2S'}:
        return calculate_ch4_h2s_mixture_limits(items)
    unknown = [c.component_id for c in items if c.mole_fraction > 0 and c.component_id.upper() not in DATA.keys() | INERTS]
    if unknown:
        raise M3VceLinkError('unsupported_composition', 'components',
                            '当前VCE可燃限资料不支持组分：'+ '、'.join(unknown)+'；请补充并审核对应模型资料，不能删除组分后计算。')
    fuel = [c for c in items if c.component_id.upper() in DATA and c.mole_fraction > 0]
    if not fuel:
        raise M3VceLinkError('no_combustible_components', 'components', '天然气组成中没有具有已知可燃限的可燃组分，无法进行VCE计算。')
    lower = 1/math.fsum(c.mole_fraction/DATA[c.component_id.upper()][0] for c in fuel)
    upper = 1/math.fsum(c.mole_fraction/DATA[c.component_id.upper()][1] for c in fuel)
    if not 0 < lower < upper < 100:
        raise M3VceLinkError('flammability_limits_invalid', 'components', '简化估算可燃限超出0～100 vol%范围；需专用含惰性气体可燃性模型，不能截断或强行计算。')
    return MixtureFlammabilityLimits(lower,upper,dataset_version=VERSION,method=METHOD,
        source_summary='ICSC乙烷0266/氢0001/异戊烷1153、NIOSH正丁烷/丙烷/正戊烷/正己烷、OSHA异丁烷；CH4/H2S沿用原数据集；AIChE CHEF混合法。'+LIMITATION)


def mixture_trace(snapshot):
    limits = mixture_limits(snapshot.components)
    return dict(**asdict(limits), concentration_basis='total_released_gas_vol_percent',
        input_fraction_unit='mole_fraction', normalization='none',
        inert_mole_fraction=math.fsum(c.mole_fraction for c in snapshot.components if c.component_id.upper() in INERTS),
        mixture_molar_mass_kg_mol=math.fsum(c.mole_fraction*c.molar_mass_kg_mol for c in snapshot.components),
        limitation=LIMITATION if limits.dataset_version==VERSION else '',mixing_source=MIXING_SOURCE,
        components=[dict(component_id=c.component_id,mole_fraction=c.mole_fraction,
            molar_mass_kg_mol=c.molar_mass_kg_mol,
            role='inert_diluent' if c.component_id.upper() in INERTS else 'combustible' if c.component_id.upper() in DATA else 'zero_fraction_not_used',
            lfl_vol_percent=DATA[c.component_id.upper()][0] if c.component_id.upper() in DATA else None,
            ufl_vol_percent=DATA[c.component_id.upper()][1] if c.component_id.upper() in DATA else None,
            source=DATA[c.component_id.upper()][2] if c.component_id.upper() in DATA else None)
            for c in snapshot.components])
