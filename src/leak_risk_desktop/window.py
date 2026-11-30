"""P0-A Qt shell; old UI's sidebar/stack/Card pattern, no old fake charts.

Business capability cards describe frozen interfaces, never execute them.
"""
from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import QByteArray, QDate, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (QCheckBox,QComboBox,QFileDialog,QFormLayout,QFrame,
    QHBoxLayout,QInputDialog,QLabel,QLineEdit,QMainWindow,QMessageBox,QPushButton,
    QScrollArea,QStackedWidget,QVBoxLayout,QWidget,QDialog,QPlainTextEdit,QListWidget,
    QApplication)
from . import SYSTEM_NAME
from .visual_theme import apply_application_theme, install_input_value_styling, read_theme_preference, theme_colors
from .workspace import WorkspaceError, WorkspaceSession
from .publications import Verification, verify_publication
from .result_browser import ResultBrowser

PAGES=('项目工作台','基础数据管理','泄漏扩散场景设置','气体扩散分析','火灾爆炸后果','个人与社会风险','结果展示')
CAPABILITIES={
 2:[('三模型场景管理','Module2Scenario：draft / ready，稳定场景ID与递增版本。仅服务模块3。','新建扩散场景'),
    ('上游发布数据','只能消费经M1数据库重新核验的正式发布包。筛查资料不可进入普通正式入口。','生成模型输入')],
 3:[('稳态高斯','gaussian_briggs_v1.1 · M3InputSnapshot / m3_input_v1.0','运行稳态高斯'),
    ('有限持续动态烟羽','gaussian_transient_plume_v0.1 · 独立合同；固定气象、不计算纵向弥散，需显式资源预算。','运行动态烟羽'),
    ('重气扩散','degadis_diagnostic_v0.1.2 · 使用已保存场景参数运行DEGADIS并保存总体浓度场。','运行重气扩散')],
 4:[('喷射火','独立 JetFireInputSnapshot；泄漏点参考影响距离，不从模块2场景自动取值。','运行喷射火'),
    ('火球','独立 FireballInputSnapshot；参与质量不等于质量泄漏率，距离和物性独立。','运行火球'),
    ('VCE 与可选稳态联动','独立 VceInputSnapshot；仅冻结条件下的稳态高斯 CH₄ + H₂S 可选关联，UFL为工程估算。','运行VCE / 关联稳态结果')],
 5:[('已有后果与个人风险','m5_risk_exchange_v1.3：只消费已有后果和完整D09信封；不重算后果、无池火。','计算个人风险'),
    ('频率、变体与社会风险','同事故模型变体不得重复计入；未知不补零；社会风险仍为筛查，缺资格/判据为未判定。','计算社会风险')],
 6:[('D31 / D32 / D34','H₂S指定高度、监测点时间曲线、可燃云切片。只读真实工件；正式H₂S伤害阈值尚未批准。','读取与展示扩散结果'),
    ('D4 / D5I / D5S','离散后果不构成连续伤害场；稀疏风险和未知掩膜必须保留；F–N保持筛查属性。','读取与展示后果 / 风险'),
    ('工件浏览与导出','本轮不实现P0-5。不加载、绘制或导出任何模型结果，也不使用示意数据。','导出 CSV / JSON / PNG')],
}

def application_icon_path() -> Path:
    """Return the source/frozen resource path for the shared application icon."""
    return Path(__file__).with_name('resources')/'app_icon.ico'

def application_icon_png_path() -> Path:
    """Return the source/frozen PNG used by the compact product header."""
    return Path(__file__).with_name('resources')/'app_icon_source.png'

def label(text: str, name: str='') -> QLabel:
    w=QLabel(text);w.setTextFormat(Qt.TextFormat.PlainText);w.setWordWrap(True)
    if name:w.setObjectName(name)
    return w

def button(text: str, callback=None) -> QPushButton:
    w=QPushButton(text);w.setCursor(Qt.CursorShape.PointingHandCursor)
    if callback is not None:w.clicked.connect(callback)
    return w

def apply_common_visuals(root: QWidget) -> None:
    """Apply reusable presentation roles without changing button behavior."""
    install_input_value_styling(root)
    primary = {
        '打开项目', '保存项目', '保存场景', '准备计算输入', '开始计算',
        '保存区域', '保存井站', '保存组成', '保存资料', '设为当前区域气象',
        '保存人口区域', '保存目标', '保存监测点', '切换到结果地图',
        '前往扩散计算', '计算风险', '播放',
    }
    for control in root.findChildren(QPushButton):
        text = control.text().replace('&', '').strip()
        if text.startswith('删除'):
            control.setProperty('role', 'danger')
        elif text in primary:
            control.setProperty('role', 'primary')
        if control.property('role'):
            control.style().unpolish(control)
            control.style().polish(control)
            control.update()
    for form in root.findChildren(QFormLayout):
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

class Card(QFrame):
    """Adapted from archived ui/widgets/common.py Card, without business code."""
    def __init__(self,title: str,subtitle: str=''):
        super().__init__();self.setObjectName('Card')
        self.box=QVBoxLayout(self);self.box.setContentsMargins(14,12,14,14);self.box.setSpacing(9)
        self.box.addWidget(label(title,'CardTitle'))
        if subtitle:self.box.addWidget(label(subtitle,'Subtitle'))

def nav_icon(index: int) -> QIcon:
    # Local vector glyphs avoid font/emoji fallback and have one stroke language.
    shapes=[
      '<path d="M3 10L12 3l9 7v11H3zM9 21v-8h6v8"/>',
      '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 4 16 4 16 0V5M4 12c0 4 16 4 16 0"/>',
      '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
      '<path d="M3 6h12c7 0 7 7 0 7H7M3 18h14M3 12h1"/>',
      '<path d="M12 2c1 6 8 8 7 14-1 8-14 8-14 0 0-4 5-7 7-14zM12 13c4 4 3 8 0 8s-4-4 0-8z"/>',
      '<path d="M12 2l9 4v6c0 5-9 10-9 10S3 17 3 12V6zM8 12l3 3 5-6"/>',
      '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 17v-5M12 17V7M17 17V9"/>']
    colors=theme_colors();icon=QIcon()
    for mode, state, color in (
        (QIcon.Mode.Normal, QIcon.State.Off, colors['muted']),
        (QIcon.Mode.Active, QIcon.State.Off, colors['accent']),
        (QIcon.Mode.Disabled, QIcon.State.Off, colors['input_disabled']),
        (QIcon.Mode.Normal, QIcon.State.On, colors['on_accent']),
        (QIcon.Mode.Active, QIcon.State.On, colors['on_accent']),
        (QIcon.Mode.Disabled, QIcon.State.On, colors['input_disabled']),
    ):
        svg='<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24"><g fill="none" stroke="'+color+'" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+shapes[index]+'</g></svg>'
        pix=QPixmap();pix.loadFromData(QByteArray(svg.encode()),'SVG');icon.addPixmap(pix,mode,state)
    return icon

class MainWindow(QMainWindow):
    def __init__(self, session: WorkspaceSession | None=None):
        super().__init__();self.session=session or WorkspaceSession()
        self.verification: Verification | None=None;self.form_dirty=False;self.reference_dirty=False;self.current_page=0
        self.setWindowTitle(SYSTEM_NAME)
        icon = QIcon(str(application_icon_path()))
        if not icon.isNull():self.setWindowIcon(icon)
        self.setMinimumSize(880,480);self.resize(1366,768)
        available=self.screen().availableGeometry()
        self.resize(min(1366,available.width()-24),min(768,available.height()-48))
        self.move(available.x()+max(0,(available.width()-self.width())//2),available.y()+max(0,(available.height()-self.height()-32)//2))
        apply_application_theme(read_theme_preference())
        root=QWidget();root.setObjectName('AppRoot');self.setCentralWidget(root)
        outer=QVBoxLayout(root);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)
        header=QFrame();header.setObjectName('TitleBar');h=QVBoxLayout(header)
        row=QHBoxLayout();row.setSpacing(11)
        self.app_icon=QLabel(header);self.app_icon.setObjectName('AppIcon');self.app_icon.setAccessibleName('软件图标')
        self.app_icon.setFixedSize(40,40);self.app_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_pixmap=QPixmap(str(application_icon_png_path()))
        if icon_pixmap.isNull():self.app_icon.hide()
        else:
            icon_dpr=max(1.0,self.screen().devicePixelRatio())
            icon_pixels=max(40,round(40*icon_dpr))
            icon_pixmap=icon_pixmap.scaled(QSize(icon_pixels,icon_pixels),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
            icon_pixmap.setDevicePixelRatio(icon_dpr)
            self.app_icon.setPixmap(icon_pixmap)
        row.addWidget(self.app_icon,0,Qt.AlignmentFlag.AlignVCenter)
        self.title=label(SYSTEM_NAME,'AppTitle');row.addWidget(self.title,1)
        self.date=label('','Date');row.addWidget(self.date);h.addLayout(row)
        meta=QHBoxLayout();self.project=label('当前项目：未打开');self.version=label('基础数据：未验证');self.save_badge=label('未打开','SaveBadge')
        meta.addWidget(self.project,2);meta.addWidget(self.version,3);meta.addWidget(self.save_badge);h.addLayout(meta);outer.addWidget(header)
        body=QHBoxLayout();body.setSpacing(0)
        side=QFrame();side.setObjectName('Sidebar');side.setFixedWidth(246);sv=QVBoxLayout(side)
        sv.addWidget(label('功能模块','SidebarTitle'));self.nav=[]
        for i,name in enumerate(PAGES):
            b=button(name,lambda checked=False,n=i:self.navigate(n));b.setObjectName('NavButton');b.setCheckable(True);b.setIcon(nav_icon(i));b.setIconSize(QSize(22,22));b.setAccessibleName(name)
            sv.addWidget(b);self.nav.append(b)
        sv.addStretch();sv.addWidget(label('P0-B · 只读结果浏览\n未连接计算与导出','SidebarFootnote'))
        sidebar_scroll=QScrollArea();sidebar_scroll.setObjectName('SidebarScroll');sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        sidebar_scroll.setWidgetResizable(True);sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.setMinimumHeight(550);sidebar_scroll.setFixedWidth(246);sidebar_scroll.setWidget(side);body.addWidget(sidebar_scroll)
        host=QWidget();hv=QVBoxLayout(host);hv.setContentsMargins(18,12,18,10)
        self.limit=label('只读接入：工作区、发布引用及已有结果。受限数据不升级；不计算、不发布、不导出。','Notice');hv.addWidget(self.limit)
        self.message=label('','Message');self.message.setVisible(False);hv.addWidget(self.message)
        self.messages_button=button('查看本项目全部消息',self.show_messages);hv.addWidget(self.messages_button)
        self.stack=QStackedWidget();hv.addWidget(self.stack,1);self.disabled_actions=[]
        self.stack.addWidget(self.workbench());self.stack.addWidget(self.publications_page())
        for i in range(2,6):self.stack.addWidget(self.capability_page(i))
        self.result_browser=ResultBrowser(self.session,self.refresh,self.report)
        self.result_scroll=QScrollArea();self.result_scroll.setWidgetResizable(True);self.result_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.result_scroll.setWidget(self.result_browser);self.stack.addWidget(self.result_scroll)
        body.addWidget(host,1);outer.addLayout(body,1)
        self.status=label('就绪：无求解器连接','Status');outer.addWidget(self.status)
        for shortcut,fn in [('Ctrl+N',self.new_project),('Ctrl+O',self.open_dialog),('Ctrl+S',self.save_project)]:
            a=QAction(self);a.setShortcut(QKeySequence(shortcut));a.triggered.connect(fn);self.addAction(a)
        self.timer=QTimer(self);self.timer.timeout.connect(self.update_date);self.timer.start(60000);self.update_date()
        self.load_form();self.refresh()

    def scroll_page(self,title,subtitle):
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.Shape.NoFrame)
        content=QWidget();layout=QVBoxLayout(content);layout.setContentsMargins(14,12,14,16);layout.setSpacing(12)
        layout.addWidget(label(title,'PageTitle'));layout.addWidget(label(subtitle,'Subtitle'));scroll.setWidget(content)
        return scroll,layout

    def workbench(self):
        page,box=self.scroll_page('项目工作台','工作区保存外层引用；不复制基础数据、不改写已发布版本或历史计算工件。')
        row=QHBoxLayout();self.new_button=button('创建工作区',self.new_project);self.open_button=button('打开工作区',self.open_dialog);self.save_button=button('保存工作区',self.save_project)
        for b in (self.new_button,self.open_button,self.save_button):row.addWidget(b)
        self.readonly_open=QCheckBox('以只读方式打开');row.addWidget(self.readonly_open);row.addStretch();box.addLayout(row)
        c=Card('项目与M1数据库引用','创建的是应用工作区，不会新建、迁移或修改M1数据库。')
        form=QFormLayout();self.name_edit=QLineEdit();self.name_edit.setAccessibleName('工作区名称')
        self.db_edit=QLineEdit();self.db_edit.setAccessibleName('M1数据库绝对路径');self.db_edit.setPlaceholderText('选择已存在的M1 SQLite数据库（可稍后登记）')
        self.asset_edit=QLineEdit();self.asset_edit.setAccessibleName('M1来源资产根目录');self.asset_edit.setPlaceholderText('仅当发布包引用外部来源资产时需要')
        form.addRow('工作区名称',self.name_edit)
        for title,edit,directory in [('M1数据库',self.db_edit,False),('来源资产根目录',self.asset_edit,True)]:
            row=QHBoxLayout();row.addWidget(edit);pick=button('选择…',lambda checked=False,e=edit,d=directory:self.pick_reference(e,d));row.addWidget(pick)
            form.addRow(title,row)
        c.box.addLayout(form);box.addWidget(c)
        self.path_label=label('索引文件：尚未保存');self.refs_label=label('场景和结果引用：无');box.addWidget(self.path_label);box.addWidget(self.refs_label)
        self.result_summary=QListWidget();self.result_summary.setAccessibleName('当前项目已登记结果摘要');self.result_summary.setMaximumHeight(125);box.addWidget(self.result_summary)
        result_row=QHBoxLayout();self.existing_results_button=button('查看当前项目已有结果列表',lambda:self.navigate(6))
        result_row.addWidget(self.existing_results_button);result_row.addStretch(1);box.addLayout(result_row)
        box.addWidget(label('提示：工作区保存成功不等于数据已发布，也不等于工程模型或风险结果已批准。','Notice'));box.addStretch()
        for edit in (self.name_edit,self.db_edit,self.asset_edit):edit.textEdited.connect(self.mark_dirty)
        return page

    def publications_page(self):
        page,box=self.scroll_page('基础数据 · 已知发布包验证','不扫描数据库填充列表。仅对用户明确指定的包ID或完整发布JSON执行M1只读核验。')
        c=Card('登记明确的发布引用','正常验证要求当前正式资格；历史模式仅查阅，不能进入普通M2正式流程。')
        form=QFormLayout();self.bundle_id=QLineEdit();self.bundle_id.setAccessibleName('已知发布包ID')
        self.bundle_path=QLineEdit();self.bundle_path.setAccessibleName('完整发布包JSON路径')
        self.bundle_id.textEdited.connect(self.mark_reference_dirty);self.bundle_path.textEdited.connect(self.mark_reference_dirty)
        form.addRow('已知包ID（二选一）',self.bundle_id)
        row=QHBoxLayout();row.addWidget(self.bundle_path);row.addWidget(button('选择JSON…',self.pick_bundle));form.addRow('完整包JSON（二选一）',row)
        self.history=QCheckBox('仅历史查阅（不得用于普通正式入口）');form.addRow(self.history)
        c.box.addLayout(form);self.register_button=button('验证并登记引用',self.register_bundle);c.box.addWidget(self.register_button);box.addWidget(c)
        self.bundle_combo=QComboBox();self.bundle_combo.setAccessibleName('已登记发布引用');box.addWidget(self.bundle_combo)
        self.select_button=button('重新验证所选引用',self.select_bundle);box.addWidget(self.select_button)
        self.validation_label=label('未验证。H₂S / CH₄及坐标版本以M1实际发布包为准。','Notice');box.addWidget(self.validation_label)
        box.addWidget(label('本轮不提供审核、发布或基础数据编辑；没有读取或修改模型输入。','Subtitle'));box.addStretch();return page

    def capability_page(self,index):
        page,box=self.scroll_page(PAGES[index],'按当前冻结能力规划的业务入口；本轮仅受控导航，不提交业务请求。')
        for title,description,action in CAPABILITIES[index]:
            card=Card(title,description);b=button(action);b.setEnabled(False);b.setToolTip('P0-A未接通此操作，不会调用模型或读取结果')
            card.box.addWidget(b);card.box.addWidget(label('未接通 · 后续需正式合同与应用适配层','DisabledReason'));box.addWidget(card);self.disabled_actions.append(b)
        box.addStretch();return page

    def update_date(self): self.date.setText('本机日期  '+QDate.currentDate().toString('yyyy-MM-dd'))
    def mark_dirty(self,*_):self.form_dirty=True;self.verification=None;self.refresh()
    def mark_reference_dirty(self,*_):self.reference_dirty=True;self.verification=None;self.refresh()
    def report(self,error):
        field=getattr(error,'field','workspace')
        self.session.notify(self.current_page,getattr(error,'code','ui_input_error'),f'{field}: {error}\n处理：核对路径、精确版本和来源资格；不会自动补值或绕过验证。');self.refresh()
    def show_messages(self):
        dialog=QDialog(self);dialog.setWindowTitle('当前工作区 · 消息与阻断记录');dialog.resize(760,420)
        box=QVBoxLayout(dialog);view=QPlainTextEdit();view.setReadOnly(True)
        view.setPlainText('\n\n'.join(f'[{PAGES[m.page]} / {m.code}] {m.text}' for m in self.session.messages) or '当前项目尚无消息。')
        box.addWidget(view);box.addWidget(button('关闭',dialog.accept));dialog.exec()
    def load_form(self):
        d=self.session.document
        for e,v in ((self.name_edit,'' if d is None else d.name),(self.db_edit,'' if d is None else d.m1_database or ''),(self.asset_edit,'' if d is None else d.asset_root or '')):e.setText(v)
        self.form_dirty=False
    def apply_form(self):
        if not self.form_dirty:return
        d=self.session.document;db=self.db_edit.text().strip() or None;assets=self.asset_edit.text().strip() or None
        if d and d.publications and db!=d.m1_database:raise WorkspaceError('database_binding_locked','m1_database','已有发布引用绑定数据库；请新建工作区，不可混用引用')
        self.session.revise(name=self.name_edit.text().strip(),m1_database=db,asset_root=assets)
        self.form_dirty=False;self.verification=None
    def confirm_unsaved(self) -> str:
        reply=QMessageBox.question(self,'未保存修改','离开前是否保存工作区修改？取消将留在当前页面。',QMessageBox.StandardButton.Save|QMessageBox.StandardButton.Discard|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        return {QMessageBox.StandardButton.Save:'save',QMessageBox.StandardButton.Discard:'discard'}.get(reply,'cancel')
    def guard_leave(self) -> bool:
        if self.reference_dirty:
            if not self.confirm_reference_discard():return False
            self.bundle_id.clear();self.bundle_path.clear();self.reference_dirty=False
        if not (self.form_dirty or self.session.dirty):return True
        choice=self.confirm_unsaved()
        if choice=='cancel':return False
        if choice=='save':return self.save_project()
        self.session.discard();self.load_form();self.verification=None;return True
    def confirm_reference_discard(self) -> bool:
        reply=QMessageBox.question(self,'尚未验证的发布引用','此引用尚未验证登记，不会随工作区保存。放弃输入并离开，或取消后先完成验证。',QMessageBox.StandardButton.Discard|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)
        return reply==QMessageBox.StandardButton.Discard
    def navigate(self,index):
        if index==self.current_page:self.refresh();return
        if not self.guard_leave():self.refresh();return
        self.current_page=index;self.stack.setCurrentIndex(index)
        if index==2:self.revalidate_selected()  # Never use a cached approval for the M2 page.
        if index==6:self.result_browser.reload()
        self.refresh();self.nav[index].setFocus()
    def new_project(self):
        if not self.guard_leave():return
        name,ok=QInputDialog.getText(self,'创建工作区','工作区名称（不创建工程样例）')
        if ok:
            try:self.session.create(name.strip());self.reset_context()
            except ValueError as e:self.report(e)
    def open_dialog(self):
        name,_=QFileDialog.getOpenFileName(self,'打开工作区索引','','工作区索引 (*.json)')
        if name:self.open_project(name,readonly=self.readonly_open.isChecked())
    def open_project(self,path,*,readonly=False):
        if not self.guard_leave():return False
        try:
            self.session.open(path,readonly=readonly);self.reset_context();self.check_references();self.revalidate_selected();self.refresh()
            return True
        except (OSError,ValueError) as e:self.report(e)
        return False
    def check_references(self):
        d=self.session.document
        if d is None:return
        refs=[('m1_database',d.m1_database),('asset_root',d.asset_root)]
        refs.extend(('publication',r.bundle_file) for r in d.publications)
        refs.extend(('artifact',r.path) for r in (*d.scenario_refs,*d.result_refs))
        for field,path in refs:
            if path is not None and not Path(path).exists():
                self.report(WorkspaceError('reference_missing',field,f'引用文件或目录缺失：{path}；不创建或替换'))
    def reset_context(self):
        self.verification=None;self.reference_dirty=False;self.bundle_id.clear();self.bundle_path.clear();self.history.setChecked(False)
        self.current_page=0;self.stack.setCurrentIndex(0);self.load_form();self.refresh()
        self.result_browser.reset()
    def save_project(self) -> bool:
        try:
            self.apply_form();p=self.session.path
            if p is None:
                name,_=QFileDialog.getSaveFileName(self,'保存新工作区','','工作区索引 (*.json)')
                if not name:return False
                p=Path(name)
            self.session.save(p);self.session.notify(self.current_page,'workspace_saved','工作区已写入并成功回读；未写入任何模型数据。');self.refresh();return True
        except (OSError,ValueError) as e:
            self.session.state='save_failed';self.report(e);return False
    def pick_reference(self,edit,directory):
        path=QFileDialog.getExistingDirectory(self,'选择明确的资产根目录') if directory else QFileDialog.getOpenFileName(self,'选择现有M1数据库','','SQLite (*.sqlite *.db);;所有文件 (*)')[0]
        if path and not self.session.readonly:edit.setText(str(Path(path).resolve()));self.mark_dirty()
    def pick_bundle(self):
        path,_=QFileDialog.getOpenFileName(self,'选择完整M1发布包','','JSON (*.json)')
        if path:self.bundle_path.setText(str(Path(path).resolve()));self.bundle_id.clear();self.mark_reference_dirty()
    def register_bundle(self):
        self.verification=None
        try:
            self.apply_form();d=self.session.document
            if d is None:raise WorkspaceError('no_project','workspace','请先创建或打开工作区')
            result=verify_publication(d,bundle_id=self.bundle_id.text().strip() or None,bundle_file=self.bundle_path.text().strip() or None,historical=self.history.isChecked())
            refs={r.bundle_id:r for r in d.publications}
            if result.reference.bundle_id in refs and refs[result.reference.bundle_id]!=result.reference:raise WorkspaceError('publication_binding_mismatch','bundle','已登记引用不同，不自动替换')
            refs[result.reference.bundle_id]=result.reference
            self.session.revise(m1_project_id=result.reference.project_id,publications=tuple(refs.values()),selected_bundle_id=result.reference.bundle_id if result.formal_eligible else None)
            self.reference_dirty=False;self.verification=result;self.refresh()
        except (OSError,ValueError) as e:self.report(e)
    def select_bundle(self):
        self.verification=None
        try:
            self.apply_form();d=self.session.document;bid=self.bundle_combo.currentData()
            if d is None or bid is None:raise WorkspaceError('no_publication','bundle','没有已登记引用')
            ref=next(r for r in d.publications if r.bundle_id==bid)
            result=verify_publication(d,reference=ref,historical=self.history.isChecked())
            if not self.session.readonly:self.session.revise(selected_bundle_id=ref.bundle_id if result.formal_eligible else None)
            self.verification=result;self.refresh()
        except (OSError,ValueError) as e:self.report(e)
    def revalidate_selected(self):
        self.verification=None;d=self.session.document
        if d is None or d.selected_bundle_id is None:return
        try:self.verification=verify_publication(d,reference=next(r for r in d.publications if r.bundle_id==d.selected_bundle_id))
        except (OSError,ValueError) as e:self.report(e)
    def refresh(self):
        d=self.session.document;ro=self.session.readonly
        self.project.setText('当前项目：'+('未打开' if d is None else d.name))
        names={'empty':'未打开','unsaved':'尚未保存','dirty':'有未保存修改','saved':'已保存（回读通过）','save_failed':'保存失败','readonly':'只读'}
        self.save_badge.setText('保存失败 · 修改尚未确认落盘' if self.session.state=='save_failed' else '有未保存修改' if self.form_dirty else names[self.session.state])
        if self.reference_dirty:self.save_badge.setText(self.save_badge.text()+' · 引用待验证')
        self.save_badge.setProperty('failed',self.session.state=='save_failed');self.save_badge.style().unpolish(self.save_badge);self.save_badge.style().polish(self.save_badge)
        v=self.verification
        self.version.setText('基础数据：'+(f'{v.reference.project_id} / v{v.reference.project_version} · '+('正式资格已验证' if v.formal_eligible else '仅历史查阅') if v else '未验证，不可进入正式场景'))
        self.version.setToolTip(self.version.text())
        self.validation_label.setText('未验证。H₂S / CH₄及坐标版本以M1实际发布包为准。' if v is None else f'{v.detail}\n包ID：{v.reference.bundle_id}\n发布时间：{v.published_at}\n来源质量：{v.quality}\n内容指纹：{v.reference.payload_sha256}')
        self.save_button.setEnabled(d is not None and not ro)
        for e in (self.name_edit,self.db_edit,self.asset_edit):e.setEnabled(d is not None and not ro)
        self.register_button.setEnabled(d is not None and not ro);self.select_button.setEnabled(d is not None and bool(d.publications))
        previous=self.bundle_combo.currentData();self.bundle_combo.blockSignals(True);self.bundle_combo.clear()
        if d:
            for r in d.publications:self.bundle_combo.addItem(f'{r.bundle_id} · 项目版本 {r.project_version}',r.bundle_id)
            chosen=previous or d.selected_bundle_id
            if chosen:self.bundle_combo.setCurrentIndex(self.bundle_combo.findData(chosen))
        self.bundle_combo.blockSignals(False)
        self.path_label.setText('索引文件：'+(str(self.session.path) if self.session.path else '尚未保存'))
        self.refs_label.setText('没有项目及结果引用' if d is None else f'当前项目：场景引用 {len(d.scenario_refs)} 项 / 已有结果引用 {len(d.result_refs)} 项；打开结果列表重新核验，引用不等于工程批准。')
        self.result_summary.clear()
        if d and d.result_refs:
            for r in d.result_refs:self.result_summary.addItem(getattr(r,'title',r.artifact_id)+' · 原引用待重新核验 · '+r.version)
        else:self.result_summary.addItem('空状态：没有已登记结果，不使用演示数据。')
        for i,b in enumerate(self.nav):b.setChecked(i==self.current_page)
        messages=self.session.messages
        failures=[m for m in messages if m.code!='workspace_saved']
        visible=failures[-1:] if failures else messages[-1:]
        self.message.setVisible(bool(visible));self.message.setText('\n'.join(f'[{PAGES[m.page]} / {m.code}] {m.text}' for m in visible))
        self.messages_button.setText(f'查看本项目全部消息（{len(messages)}）')
        # Full persistent message history remains accessible, not silently lost.
        self.message.setToolTip('\n'.join(f'[{PAGES[m.page]} / {m.code}] {m.text}' for m in messages))
        self.status.setText('P0-B | '+PAGES[self.current_page]+' | 已有结果只读；计算、发布及导出未接通')
    def closeEvent(self,event: QCloseEvent):
        if self.guard_leave():event.accept()
        else:event.ignore()
