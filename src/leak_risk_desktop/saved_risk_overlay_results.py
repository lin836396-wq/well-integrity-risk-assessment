"""Module 6: display saved M5 overlay values; no selection or calculation controls."""
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from PySide6.QtCore import Qt, QEvent, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QComboBox, QSplitter, QTabWidget, QPlainTextEdit)
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.font_manager import FontProperties
from .risk_map import RiskMap
from .saved_risk_overlay import saved_severity
from .saved_risk_overlay_store import overlay_rows, load_overlay
from .saved_risk_overlay_dialog import display_name
from .fn_plot_style import setup_fn_axes, draw_fn_background, fn_line_style, finish_fn_plot


CONSEQUENCES = {'fireball': '火球', 'jet_fire': '喷射火', 'vce': 'VCE', 'toxic_dispersion': '有毒扩散'}


def saved_fn_steps(fn, rows):
    """Select saved values at severity endpoints; never calculate risk in M6.

    F(N) includes the branch at its severity endpoint. A pre-step therefore
    drops immediately AFTER that endpoint, not one person before it.
    """
    severities = set()
    for row in rows:
        for branch in row.fatalities:
            n = branch.expected_fatalities
            if n is None or not math.isfinite(n) or n < 0:
                raise ValueError('分支期望死亡人数未知，无法确定阶梯端点。')
            severity = saved_severity(branch)
            if severity > 0:
                severities.add(severity)
    values = {p.n_threshold: p.exceedance_frequency_a_inv for p in fn}
    thresholds = sorted({1} | severities)
    if any(n not in values for n in thresholds):
        raise ValueError('保存的 F–N 结果缺少死亡人数阈值，需在模块5重新保存叠加结果。')
    if any(not math.isfinite(values[n]) or values[n] < 0 for n in thresholds):
        raise ValueError('保存的 F–N 阈值频率无效。')
    return [(n, values[n]) for n in thresholds if values[n] > 0]


def saved_time(value):
    try:
        return datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError, TypeError):
        return '保存时间未记录'


class SavedRiskOverlayResults(QWidget):
    def __init__(self, host, embedded=True, criteria_provider=None):
        super().__init__()
        self.host, self.output = host, None
        self.criteria_provider = criteria_provider or (lambda: None)
        self.loaded_key = None
        box = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel('已保存的叠加结果'))
        self.records = QComboBox(); bar.addWidget(self.records, 1)
        self.refresh = QPushButton('刷新结果'); bar.addWidget(self.refresh)
        box.addLayout(bar)
        self.note = QLabel('请先在模块5勾选并保存叠加结果。')
        self.note.setWordWrap(False)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.note)
        self.tabs = QTabWidget(); box.addWidget(self.tabs, 1)
        plots = self.plots = QSplitter(Qt.Orientation.Horizontal)
        self.map = RiskMap(); self.map.canvas.setMinimumWidth(320)
        self.map.title_margin_px = 32; self.map.colorbar_margin_px = 110
        self.map.layout().setAlignment(Qt.AlignmentFlag.AlignTop)
        self.map.installEventFilter(self)
        self.map.smooth_risk = False; self.map.show_grid = False
        self.figure = Figure(layout='constrained'); self.canvas = FigureCanvasQTAgg(self.figure)
        self.figure.get_layout_engine().set(w_pad=2/72, h_pad=2/72)
        self.canvas.setMinimumWidth(300)
        self.fn_levels = []
        self.canvas.mpl_connect('motion_notify_event', self.fn_hover)
        self.canvas.mpl_connect('figure_leave_event', lambda event: self.canvas.setToolTip(''))
        plots.addWidget(self.map); plots.addWidget(self.canvas)
        plots.setStretchFactor(0, 1); plots.setStretchFactor(1, 1)
        plots.setSizes([600, 400])
        plots.setChildrenCollapsible(False)
        self.tabs.addTab(plots, '风险图与F–N曲线')
        self.parameters = QPlainTextEdit(); self.parameters.setReadOnly(True)
        self.tabs.addTab(self.parameters, '参数与参与场景')
        self.refresh.clicked.connect(self.reload)
        self.records.currentIndexChanged.connect(self.select)
        self.clear_output()

    def project_key(self):
        s = self.host.session
        return getattr(s, 'path', None), getattr(getattr(s, 'document', None), 'workspace_id', None)

    def showEvent(self, event):
        super().showEvent(event)
        self.activate()

    def activate(self):
        # The same project may have received a new M5 task while this page was hidden.
        if self.isVisible(): self.reload()

    def shutdown(self):
        pass

    def eventFilter(self, obj, event):
        if obj is self.map and event.type() == QEvent.Type.Resize:
            # Wait for the splitter to assign the final canvas width. The map's
            # own equal-aspect axes and all geographic interactions stay intact.
            QTimer.singleShot(0, self.fit_map_canvas)
        return super().eventFilter(obj, event)

    def fit_map_canvas(self):
        if self.map.grid is None:
            self.map.canvas.setMaximumHeight(16777215)
            return
        # RiskMap reserves these logical-pixel margins, scaled internally by DPI.
        # Use its current geographic aspect, not the window's aspect. This caps
        # unused canvas height without cropping or resetting the user's viewport.
        ratio = self.map.ax.get_data_ratio() * float(self.map.ax.get_aspect())
        right = self.map.colorbar_margin_px + 24 if self.map._colourbar_ax is not None else 18
        width = max(40, self.map.canvas.width() - 68 - right)
        height = max(self.map.canvas.minimumHeight(), math.ceil(width * ratio + self.map.title_margin_px + 49))
        self.map.canvas.setMaximumHeight(height)

    def reset(self):
        self.loaded_key = None
        self.records.blockSignals(True); self.records.clear(); self.records.blockSignals(False)
        self.clear_output()
        self.note.setText('请先在模块5勾选并保存叠加结果。')

    def clear_output(self):
        self.output = None
        self.fn_levels = []
        self.canvas.setToolTip('')
        self.note.setToolTip('')
        self.display_notes = []
        self.empty_map('请在模块5保存叠加结果后查看')
        self.figure.clear(); self.canvas.draw_idle(); self.parameters.clear()

    def reload(self):
        old = self.records.currentData() if self.loaded_key == self.project_key() else None
        if self.loaded_key != self.project_key(): self.reset()
        if not getattr(self.host.session, 'path', None): return
        try:
            rows = overlay_rows(self.host.trial_runs())
            self.records.blockSignals(True); self.records.clear()
            for task, request, state in rows:
                label = f"所选场景叠加风险｜{len(request['inputs']['sources'])}项结果｜{saved_time(request['created_at'])}（北京时间）"
                self.records.addItem(label, task)
            preferred = getattr(self.host, '_overlay_preferred_task', None)
            selected = preferred if self.records.findData(preferred) >= 0 else old
            self.records.setCurrentIndex(max(0, self.records.findData(selected)))
            self.records.blockSignals(False); self.loaded_key = self.project_key()
            self.select()
        except (ValueError, OSError, KeyError, TypeError) as exc:
            self.records.blockSignals(False); self.clear_output(); self.note.setText(str(exc))

    def select(self, *args):
        self.clear_output()
        task = self.records.currentData()
        if not task:
            self.note.setText('暂无已保存的叠加结果。请在模块5“场景风险叠加”勾选并计算。')
            return
        try:
            output = load_overlay(self.host.trial_runs(), task)
            self.display(output)
            text = [f"所选场景叠加风险｜{len(output['rows'])}项结果｜{output['branches']}个事故分支",
                    f"保存时间：{saved_time(output['created_at'])}（北京时间）", f"叠加任务：{task}",
                    '单位：个人风险、累计频率均为次/年；死亡人数按单分支期望值合计后向上取整。',
                    '口径：直接累加已保存年风险；复用分支年频率，不再次乘概率。',
                    '范围：仅包含下列所选来源，不能解释为全部事故总风险。',
                    '个人风险状态：' + ('可用' if output['values'] is not None else '不可用'),
                    '社会风险状态：' + ('可用' if output['fn'] is not None else '不可用'),
                    'F(N) = Σ f_i（ceil(N_i) ≥ N）；各事故死亡人数不相加；零死亡分支不计入 N≥1。',
                    '图示：实心点包含端点；空心点不包含端点；超过最后端点 F=0，不在对数轴绘零。']
            text += self.display_notes
            roses = [r for r in output['rows'] if r.wind_rose]
            text += [f'风玫瑰结果：{len(roses)} 项，共 {sum(r.weather_count for r in roses)} 个天气分支；整份结果作为一项参与。',
                     f'F–N 分支台账：{sum(len(r.fatalities) for r in output["rows"])} 条；'
                     f'N≥1 的正频率参与分支：{sum(f.expected_fatalities is not None and saved_severity(f)>0 and f.annual_frequency>0 for r in output["rows"] for f in r.fatalities)} 条（未知分支不按零处理，缺项见下方）。']
            name_cache = {}
            for row, source in zip(output['rows'], output['source_bindings']):
                g = row.grid
                text += ['', '场景：' + ('、'.join(row.scene_names) or row.name),
                    f'来源任务：{row.task}；后果：{", ".join(row.kinds)}；天气分支数：{row.weather_count}',
                    f'区域：{g.region_id} 第{g.region_version}版；网格：{g.grid_id} 第{g.revision}版；高度：{g.height_m} m',
                    f'范围：X[{g.xmin}, {g.xmax}] Y[{g.ymin}, {g.ymax}] m；间距：{g.dx} × {g.dy} m',
                    '坐标定义：' + g.crs_definition,
                    f'源结果质量：个人风险 {row.ir_quality}；社会风险 {row.social_quality}',
                    '人口范围、版本和分配快照 SHA256：' + hashlib.sha256(row.population.encode('utf-8')).hexdigest(),
                    '来源输入 SHA256：' + source.request_sha256, '来源结果 SHA256：' + source.result_sha256,
                    '个人风险缺项：' + (row.ir_issue or '无'), '社会风险缺项：' + (row.social_issue or '无')]
                deaths = {f.scenario_id: f for f in row.fatalities}
                try:
                    population = json.loads(row.population)
                    plan = population.get('population_plan') or {}
                    text.append('人口分配口径：' + str(population.get('population_policy') or plan.get('policy') or '见保存的人口分配快照'))
                    text.append('人口资料来源版本：' + '；'.join(str(s.get('record_id')) + ' / ' + str(s.get('version')) for s in population.get('sources', [])))
                except (ValueError, AttributeError):
                    text.append('人口分配资料：见该来源保存快照。')
                for index, leaf in enumerate(row.leaves, 1):
                    f = deaths.get(leaf['sid'])
                    expected = f.expected_fatalities if f is not None else None
                    n = saved_severity(f) if expected is not None else '未知'
                    expected_text = '未知' if expected is None else str(expected)
                    if f is not None and f.expected_fatalities_underflow:
                        expected_text = '大于零（低于浮点数可表示范围）'
                    people = f.population_in_scope if f is not None else '未知'
                    source = leaf.get('source')
                    if leaf.get('name'):
                        name_cache[source] = leaf['name']
                    if source not in name_cache:
                        try:
                            name_cache[source] = self.host.trial_runs().describe(source).get('metadata', {}).get('name', '') if source else ''
                        except (ValueError, OSError, KeyError):
                            name_cache[source] = ''
                    name = display_name(name_cache[source] or row.name)
                    kind = CONSEQUENCES.get(leaf['kind'], leaf['kind'])
                    frequency = format(f.annual_frequency, '.12g') if f is not None else '未知'
                    weather = leaf.get('weather_label') or ('原场景天气' if leaf['weather'] == 'source_conditions' else str(leaf['weather']))
                    text.append(f"  分支 {index}：{name}｜{kind}｜天气：{weather}\n"
                        f"    已保存年频率 f_i={frequency} 次/年；期望死亡人数 N_i={expected_text}；ceil(N_i)={n} 人；范围内人口={people}")
                    text.append(f"    追溯：分支 {leaf['sid']}；父泄漏 {leaf['parent']}；后果来源 {source}")
                    if n == 0:
                        text.append('    零死亡分支：不计入 N≥1 的累计频率。')
                    if f is not None and f.fn_integer_fatalities != n:
                        text.append(f'    历史取整字段={f.fn_integer_fatalities}；叠加保存口径为对期望人数向上取整。')
            if self.fn_levels:
                text += ['', '图上阶梯（频率读取已保存叠加结果）：']
                for i, (n, frequency) in enumerate(self.fn_levels):
                    if i == 0 and len(self.fn_levels) > 1 and self.fn_levels[1][1] == frequency:
                        continue
                    lower = self.fn_levels[i-1][0] if i > 0 and self.fn_levels[i-1][1] != frequency else 0
                    text.append(f'  {lower} < N ≤ {n}：F(N)={frequency:.12g} 次/年')
                text.append(f'  N > {self.fn_levels[-1][0]}：F(N)=0 次/年（曲线结束）。')
            text += ['', '个人风险阻断原因：' + '；'.join(output['ir_issues']),
                     '社会风险阻断原因：' + '；'.join(output['social_issues'])]
            self.parameters.setPlainText('\n'.join(text))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            self.clear_output(); self.note.setText('保存的叠加结果无法显示：' + str(exc))

    def empty_map(self, message):
        self.map.set_data(None, None)
        self.map.ax.clear()
        self.map.ax.set_axis_off()
        self.map.ax.text(.5, .5, message, ha='center', va='center',
            transform=self.map.ax.transAxes, fontproperties=FontProperties(family='Microsoft YaHei'))
        self.map.canvas.draw_idle()

    def display(self, output):
        self.output = output
        self.fn_levels = []
        messages = []
        self.map.result_title = '所选场景叠加风险'
        context = None
        if output['values'] is not None:
            from .m6_gis_data import M1SpatialReader
            try:
                reader = M1SpatialReader(self.host.session)
                for ref, _, _ in reader.list_regions():
                    candidate = reader.load(ref)
                    if (candidate.region_id, candidate.version) == (output['grid'].region_id, output['grid'].region_version):
                        from modules.module5_risk.local_frame import same_frame
                        from json import dumps
                        canonical = lambda v: dumps(v, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
                        if same_frame(output['grid'].crs_definition, canonical(candidate.crs)):
                            context = candidate
                        break
            except (ValueError, OSError, KeyError) as exc:
                messages.append('底图资料不可用：' + str(exc))
            try:
                self.map.set_data(context, output['grid'], output['values'])
            except (ValueError, OSError) as exc:
                self.map.set_data(None, output['grid'], output['values'])
                messages.append('底图未加载，使用原始风险坐标：' + str(exc))
            messages.append('个人风险已生成，单位为次/年。')
        else:
            self.empty_map('个人风险无法生成\n具体缺项见“参数与参与场景”')
            messages.append('个人风险无法生成：' + '；'.join(output['ir_issues']))
        self.figure.clear()
        ax = self.figure.add_subplot()
        font = FontProperties(family='Microsoft YaHei')
        setup_fn_axes(ax, font)
        ax.set_title('所选场景叠加风险 · F–N\n判据仅作对照背景 · NOT_JUDGED（未判定）', fontproperties=font, fontsize=9)
        fn = output['fn']
        fn_error = ''
        criteria = self.criteria_provider()
        if getattr(self, 'criteria_note', ''):
            messages.append(self.criteria_note)
        background = draw_fn_background(ax, criteria,
            [p.exceedance_frequency_a_inv for p in fn or () if p.exceedance_frequency_a_inv > 0])
        messages.append('判据仅作对照背景，叠加结果仍为 NOT_JUDGED（未判定）。')
        if background:
            messages.append('对照判据来源：普通社会风险页当前结果的保存配置；'
                +criteria.standard_name+' '+criteria.standard_version+'；配置版本：'+criteria.config_version+'。')
        else:
            messages.append('普通社会风险页未载入已批准判据，不显示分区背景；不采用其他默认边界。')
            ax.set_title('所选场景叠加风险 · F–N\n未载入已批准对照判据 · NOT_JUDGED', fontproperties=font, fontsize=9)
        if fn is not None:
            try:
                self.fn_levels = saved_fn_steps(fn, output['rows'])
                self.plot_fn(ax, font, background=background)
            except ValueError as exc:
                self.fn_levels = []
                fn_error = str(exc)
                messages.append(str(exc))
                ax.text(.5, .5, str(exc), transform=ax.transAxes, ha='center', wrap=True, fontproperties=font)
            if not fn_error:
                messages.append('社会风险已生成，沿用各分支期望死亡人数合计后向上取整口径。')
        else:
            message = '社会风险无法生成：' + '；'.join(output['social_issues'])
            messages.append(message)
            ax.text(.5, .5, '社会风险缺项详见“参数与参与场景”', transform=ax.transAxes, ha='center', fontproperties=font)
        finish_fn_plot(self.figure, ax, font,
            xmax=max(1000, self.fn_levels[-1][0]*1.1) if self.fn_levels else 1000)
        self.canvas.draw_idle()
        self.fit_map_canvas()
        QTimer.singleShot(0, self.fit_map_canvas)
        self.display_notes = messages
        if fn_error:
            status = ('个人风险已生成' if output['values'] is not None else '个人风险不可用') + '｜社会风险图不可用（原因见参数页）'
        elif output['values'] is not None and fn is not None:
            status = '个人风险、社会风险均已生成'
        else:
            status = '｜'.join(('个人风险' if key == 'values' else '社会风险') +
                ('已生成' if output[key] is not None else '不可用（原因见参数页）') for key in ('values', 'fn'))
        self.note.setText(f'已选 {len(output["rows"])} 项结果｜{output["branches"]} 个事故分支｜{status}')
        self.note.setToolTip('\n'.join(display_name(m) for m in messages))

    def plot_fn(self, ax, font, *, background=False):
        if not self.fn_levels:
            if not background: ax.set_ylim(1e-9, 1)
            ax.text(.5, .5, 'N≥1 的累计频率均为 0 次/年\n无正频率曲线（对数轴不绘制零值）',
                transform=ax.transAxes, ha='center', fontproperties=font)
            return
        xs, ys = zip(*self.fn_levels)
        line, = ax.step(xs, ys, where='pre', **fn_line_style(True), label='所选场景叠加')
        color = line.get_color()
        ax.plot(xs, ys, 'o', color=color, markersize=6, linestyle='none')
        for i in range(1, len(xs)):
            if ys[i] != ys[i-1]:
                ax.plot(xs[i-1], ys[i], 'o', color=color, markerfacecolor='white', markersize=4)
        endpoints = (self.fn_levels[1:] if len(self.fn_levels) > 1 and ys[0] == ys[1] else self.fn_levels)
        if not background: ax.set_ylim(min(ys)/1.8, max(ys)*2.5)
        key = '\n'.join(f'N={n}：F={frequency:.10g}' for n, frequency in endpoints) if len(endpoints)<=6 else '悬停查看各阈值与累计频率'
        ax.text(.03, .04, key+f'\nN > {xs[-1]}：F=0，曲线在此结束',
            transform=ax.transAxes, fontproperties=font, fontsize=8, va='bottom')

    def fn_hover(self, event):
        if event.inaxes is None or event.xdata is None or event.xdata < 1 or not self.fn_levels:
            self.canvas.setToolTip('')
            return
        lower = 0
        for n, frequency in self.fn_levels:
            if event.xdata <= n:
                self.canvas.setToolTip(f'死亡人数阈值 {lower}<N≤{n} 人\n累计频率 F={frequency:.12g} 次/年')
                return
            lower = n
        self.canvas.setToolTip(f'N>{self.fn_levels[-1][0]} 人：F=0 次/年；曲线结束')
