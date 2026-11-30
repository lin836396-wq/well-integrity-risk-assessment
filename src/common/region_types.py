"""Display-only land-use classification, independent of risk target categories.

Unknown codes are retained by storage; only their presentation falls back to
other. Never infer a code from an object's name or use it in a calculation.
"""
from types import MappingProxyType

REGION_TYPES = MappingProxyType({
    'residential': ('住宅区', '#F59E0B'),
    'school': ('学校', '#2563EB'),
    'hospital': ('医院', '#7C3AED'),
    'industrial': ('工厂/生产区', '#0F766E'),
    'office': ('办公区', '#0891B2'),
    'commercial': ('商业区', '#C026D3'),
    'elderly_welfare': ('养老及福利机构', '#B45309'),
    'public_facility': ('重要公共设施', '#16A34A'),
    'other': ('其他', '#64748B'),
})
REGION_FILL_OPACITY = .30


def region_type(value):
    code = value if isinstance(value, str) else getattr(value, 'region_type', 'other')
    return code if code in REGION_TYPES else 'other'


def region_label(value):
    return REGION_TYPES[region_type(value)][0]


def region_color(value):
    return REGION_TYPES[region_type(value)][1]


def present_types(records):
    used = {region_type(record) for record in records}
    return tuple(code for code in REGION_TYPES if code in used)
