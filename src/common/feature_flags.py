"""V191 release policy. V190 source origin; NOT a reconstructed V189 source.

These release-time switches are deliberately not exposed as user settings.
Legacy single-case calculations and pre-V190 risk aggregation stay available.
"""
SOFTWARE_RENAME = True
NEW_OBJECT_COLORS = False
M5_GIS_INTEGRATION = False
NEW_LAYER_PERSISTENCE = False
MAP_HOVER = False
FN_HOVER = False
RESULT_IMAGE_EXPORT = False
WEATHER_BATCH = False
WIND_ROSE_RISK = True
EVENT_OVERLAY = False
NEW_VISUAL_REFINEMENTS = False

SYSTEM_NAME = '井完整性失效后果量化评价系统' if SOFTWARE_RENAME else '井站含硫天然气泄漏后果与风险评价系统'

def require_enabled(name):
    if not globals().get(name, False):
        raise ValueError('本版本未开放此功能。')
