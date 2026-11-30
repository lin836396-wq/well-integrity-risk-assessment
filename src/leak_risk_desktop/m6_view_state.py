"""Display-only sidecar, scoped by workspace and exact regional version."""
from pathlib import Path
import json
from PySide6.QtCore import QSaveFile, QIODevice
from .workspace import read_only

CONTOUR_LAYER_IDS = ('h2s', 'gas', 'gas_mass', 'thermal', 'overpressure', 'risk')
DEFAULT_CONTOUR_COUNT = 5
def default_contour_count(layer_id):
    from .gas_contours import DEFAULT_GAS_COUNT
    return DEFAULT_GAS_COUNT if layer_id == 'gas' else DEFAULT_CONTOUR_COUNT
MIN_CONTOUR_COUNT = 3
MAX_CONTOUR_COUNT = 12

LAYERS = (
    ('基础信息', 'base_map', '卫星底图', True),
    ('基础信息', 'boundary', '区域边界', True),
    ('基础信息', 'wells', '井站位置', True),
    ('基础信息', 'source', '泄漏点', True),
    ('基础信息', 'wind', '风向', False),
    ('目标对象', 'population', '人口区域', False),
    ('目标对象', 'targets', '敏感目标', False),
    ('扩散结果', 'h2s', 'H₂S浓度云图', False),
    ('扩散结果', 'gas', '混合气总体体积浓度云图', False),
    ('扩散结果', 'gas_mass', '重气总体质量浓度云图', False),
    ('扩散结果', 'dynamic', '动态高斯扩散', False),
    ('扩散结果', 'contours', '等值线', True),
    ('扩散结果', 'contour_labels', '等值标注', True),
    ('后果结果', 'thermal', '热辐射', False),
    ('后果结果', 'overpressure', '超压', False),
    ('风险结果', 'risk', '个人风险', False),
)

def default_layers():
    values = {key: {'visible': default, 'transparency': 0} for _, key, _, default in LAYERS}
    # Result rasters start semi-transparent so the satellite image remains
    # readable the first time a real result becomes available.
    values['h2s']['transparency'] = 40
    values['gas']['transparency'] = 40
    values['gas_mass']['transparency'] = 40
    return values

class ViewPreferences:
    def __init__(self, session):
        self.session = session
        self.owner = session.document.workspace_id if session.document else None
        self.regions = {}
        self.tasks = {}
        self.palettes = {}
        self.smoothings = {}
        self.contour_counts = {}
        self.jet_palettes = {}
        self.m3_selected_scenario_id = None
        self._m3_selection_touched = False
        self._contour_counts_touched = False
        self.selected = None
        self.warning = ''
        self.path = Path(session.path).with_suffix('.m6-view.json') if session.path else None
        if not self.path or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            version = data.get('version')
            if version not in (1, 2, 3, 4, 5, 6, 7, 8, 9) or data.get('owner') != self.owner:
                raise ValueError('different owner or version')
            if not isinstance(data.get('regions'), dict):
                raise ValueError('invalid preferences')
            for region, values in data['regions'].items():
                if not isinstance(values, dict):
                    raise ValueError('invalid layer settings')
                normalized = default_layers()
                for key in normalized:
                    entry = values.get(key, normalized[key])
                    if not isinstance(entry, dict) or type(entry.get('visible')) is not bool or type(entry.get('transparency')) is not int or not 0 <= entry['transparency'] <= 100:
                        raise ValueError('invalid layer settings')
                    normalized[key] = dict(entry)
                # V1 stored inactive result placeholders at 0% transparency.
                # They had no renderer, so migrate only untouched hidden
                # placeholders to the new semi-transparent first-use default.
                if version == 1:
                    for key in ('h2s', 'gas'):
                        if not normalized[key]['visible'] and normalized[key]['transparency'] == 0:
                            normalized[key]['transparency'] = 40
                self.regions[region] = normalized
            self.selected = data.get('selected') if isinstance(data.get('selected'), str) else None
            jet_palettes = data.get('jet_palettes', {})
            if (not isinstance(jet_palettes, dict) or
                    any(not isinstance(k, str) or v not in ('red_blue', 'red_light')
                        for k, v in jet_palettes.items())):
                raise ValueError('invalid jet palette settings')
            self.jet_palettes = dict(jet_palettes)
            tasks = data.get('tasks', {})
            if version in (3, 4, 5, 6, 7, 8, 9):
                if not isinstance(tasks, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                                      for k, v in tasks.items()):
                    raise ValueError('invalid result selections')
                self.tasks = dict(tasks)
            palettes = data.get('palettes', {}) if version in (4, 5, 6, 7, 8, 9) else {}
            if not isinstance(palettes, dict):
                raise ValueError('invalid palette settings')
            for region, values in palettes.items():
                if (not isinstance(region, str) or not isinstance(values, dict) or
                        any(key not in ('h2s', 'gas', 'gas_mass') or value not in ('multicolor', 'purple', 'orange')
                            for key, value in values.items())):
                    raise ValueError('invalid palette settings')
                self.palettes[region] = dict(values)
            smoothings = data.get('smoothings', {}) if version in (5, 6, 7, 8, 9) else {}
            if not isinstance(smoothings, dict):
                raise ValueError('invalid smoothing settings')
            for region, values in smoothings.items():
                if (not isinstance(region, str) or not isinstance(values, dict) or
                        any(key not in ('h2s', 'gas', 'gas_mass') or type(value) is not bool
                            for key, value in values.items())):
                    raise ValueError('invalid smoothing settings')
                self.smoothings[region] = dict(values)
            contour_counts = data.get('contour_counts', {}) if version in (7, 8, 9) else {}
            if not isinstance(contour_counts, dict):
                raise ValueError('invalid contour count settings')
            for region, values in contour_counts.items():
                if (not isinstance(region, str) or not isinstance(values, dict) or
                        any(key not in CONTOUR_LAYER_IDS or type(value) is not int or
                            not MIN_CONTOUR_COUNT <= value <= MAX_CONTOUR_COUNT
                            for key, value in values.items())):
                    raise ValueError('invalid contour count settings')
                self.contour_counts[region] = dict(values)
            selected_scenario = data.get('m3_selected_scenario_id') if version in (6, 7, 8, 9) else None
            if selected_scenario is not None and not isinstance(selected_scenario, str):
                raise ValueError('invalid M3 scenario selection')
            self.m3_selected_scenario_id = selected_scenario
        except (OSError, ValueError, TypeError, AttributeError):
            self.regions = {}
            self.tasks = {}
            self.palettes = {}
            self.smoothings = {}
            self.contour_counts = {}
            self.jet_palettes = {}
            self.m3_selected_scenario_id = None
            self.warning = '显示设置无法读取，已使用默认值；原资料未改变。'

    def layers(self, region):
        return self.regions.setdefault(region, default_layers())

    def selected_task(self, region):
        return self.tasks.get(region)

    def set_selected_task(self, region, task_id):
        if task_id:
            self.tasks[region] = task_id
        else:
            self.tasks.pop(region, None)

    def palette(self, region, layer_id):
        return self.palettes.get(region, {}).get(layer_id, 'multicolor')

    def set_palette(self, region, layer_id, palette_id):
        if layer_id not in ('h2s', 'gas', 'gas_mass') or palette_id not in ('multicolor', 'purple', 'orange'):
            raise ValueError('invalid palette setting')
        self.palettes.setdefault(region, {})[layer_id] = palette_id

    def smoothing(self, region, layer_id):
        return self.smoothings.get(region, {}).get(layer_id, True)

    def set_smoothing(self, region, layer_id, enabled):
        if layer_id not in ('h2s', 'gas', 'gas_mass') or type(enabled) is not bool:
            raise ValueError('invalid smoothing setting')
        self.smoothings.setdefault(region, {})[layer_id] = enabled

    def contour_count(self, region, layer_id):
        if layer_id not in CONTOUR_LAYER_IDS:
            raise ValueError('invalid contour layer')
        return self.contour_counts.get(region, {}).get(layer_id, default_contour_count(layer_id))

    def set_contour_count(self, region, layer_id, count):
        if (layer_id not in CONTOUR_LAYER_IDS or type(count) is not int or
                not MIN_CONTOUR_COUNT <= count <= MAX_CONTOUR_COUNT):
            raise ValueError('invalid contour count setting')
        self.contour_counts.setdefault(region, {})[layer_id] = count
        self._contour_counts_touched = True

    def set_m3_selected_scenario(self, scenario_id):
        if scenario_id is not None and (not isinstance(scenario_id, str) or not scenario_id.strip()):
            raise ValueError('invalid M3 scenario selection')
        self.m3_selected_scenario_id = scenario_id
        self._m3_selection_touched = True

    def save(self):
        if not self.path or not self.session.document:
            return '请先保存项目；显示设置暂存于本次会话。'
        if self.session.document.workspace_id != self.owner:
            return '当前项目已切换，请刷新显示设置。'
        try:
            if getattr(self.session,'readonly',False) or read_only(Path(self.session.path)) or self.session.document != self.session.saved:
                return '项目只读或尚未保存；显示设置暂存于本次会话。'
            selected_scenario = self.m3_selected_scenario_id
            contour_counts = self.contour_counts
            # Other pages may hold a ViewPreferences instance created before
            # the calculation-page selection changed.  Preserve the on-disk
            # stable scenario ID unless this instance explicitly changed it.
            if not self._m3_selection_touched and self.path.is_file():
                try:
                    existing = json.loads(self.path.read_text(encoding='utf-8'))
                    if (existing.get('version') in (6, 7, 8, 9) and existing.get('owner') == self.owner
                            and isinstance(existing.get('m3_selected_scenario_id'), str)):
                        selected_scenario = existing['m3_selected_scenario_id']
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
            if not self._contour_counts_touched and self.path.is_file():
                try:
                    existing = json.loads(self.path.read_text(encoding='utf-8'))
                    stored = existing.get('contour_counts', {}) if existing.get('version') in (7, 8, 9) else {}
                    if existing.get('owner') == self.owner and isinstance(stored, dict):
                        contour_counts = stored
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
            payload = json.dumps(dict(version=9, owner=self.session.document.workspace_id,
                                      selected=self.selected, regions=self.regions, tasks=self.tasks,
                                      palettes=self.palettes, smoothings=self.smoothings,
                                      contour_counts=contour_counts,
                                      jet_palettes=self.jet_palettes,
                                      m3_selected_scenario_id=selected_scenario),
                                 ensure_ascii=False).encode('utf-8')
            target = QSaveFile(str(self.path))
            if not target.open(QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(target.errorString())
            if target.write(payload) != len(payload):
                target.cancelWriting()
                raise OSError('incomplete write')
            if not target.commit():
                raise OSError(target.errorString())
        except OSError:
            return '显示设置未能保存；本次显示仍有效，请检查项目位置是否可写。'
        return '显示设置已保存。'
