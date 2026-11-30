"""User-facing population-area and sensitive-target editor."""
from __future__ import annotations

from math import hypot

from pydantic import ValidationError
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QBrush, QMouseEvent, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox, QPushButton, QScrollArea, QSplitter,
    QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from modules.module1_basic_data.population_targets import (
    INCLUSION_LABELS, M5_TARGET_CATEGORIES, LocalGeometry, LocalPoint,
    geometries_overlap,
)
from .m1_map import EngineeringMapView
from .m1_population import PopulationTargetManager
from .m1_region import M1UiError, local_to_pixel, pixel_to_local
from .map_theme import type_combo, select_type, type_legend, update_type_legend, type_fill
from common.region_types import region_color, region_label


def _button(text, callback):
    result=QPushButton(text); result.clicked.connect(callback); return result


def _integer(edit, label, *, optional=False):
    raw=edit.text().strip()
    if optional and not raw: return None
    if not raw or not raw.isdigit(): raise ValueError(f"{label}必须为非负整数")
    return int(raw)


def _number(edit, label):
    raw=edit.text().strip()
    try: value=float(raw)
    except ValueError as error: raise ValueError(f"{label}必须为有效数值") from error
    if not (value >= 0 and value < float("inf")): raise ValueError(f"{label}必须为有限非负数值")
    return value


class ObjectList(QTableWidget):
    """Read-only object list with an explicit classification column.

    Preserve the editor's existing row-selection API; no second object store.
    """
    currentRowChanged = Signal(int)

    def __init__(self, last_heading):
        super().__init__(0, 3)
        self.setHorizontalHeaderLabels(['名称', '区域类型', last_heading])
        self.verticalHeader().hide()
        self.setMinimumWidth(220)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.currentCellChanged.connect(lambda row, _col, previous, _oldcol:
                                       self.currentRowChanged.emit(row) if row != previous else None)

    def add_record(self, record, last_value):
        row=self.rowCount();self.insertRow(row)
        for column,text in enumerate((record.name,region_label(record),str(last_value))):
            item=QTableWidgetItem(text);item.setToolTip(text)
            self.setItem(row,column,item)
        self.item(row).setData(Qt.ItemDataRole.UserRole,record)

    def item(self,row,column=0): return super().item(row,column)
    def count(self): return self.rowCount()
    def clear(self): self.setRowCount(0)
    def setCurrentRow(self,row): self.setCurrentCell(row,0)


class PopulationMapView(EngineeringMapView):
    geometryCompleted=Signal(object)

    def __init__(self,parent=None):
        super().__init__(parent); self._draw_mode=None; self._draw_points=[]; self._overlays=[]; self._drawing_items=[]; self.setMouseTracking(True); self.viewport().setMouseTracking(True)

    def clear_map(self):
        # QGraphicsScene.clear() destroys C++ items immediately.  Drop Python
        # wrappers first so a later layer refresh never dereferences them.
        self._overlays=[]; self._drawing_items=[]
        super().clear_map()

    def begin_draw(self, mode):
        self._clear_drawing_items(); self._draw_mode=mode; self._draw_points=[]; self.set_click_enabled(True)

    def cancel_draw(self):
        self._clear_drawing_items(); self._draw_mode=None; self._draw_points=[]; self.set_click_enabled(False)

    @property
    def drawing(self): return self._draw_mode is not None

    def _clear_drawing_items(self):
        for item in self._drawing_items:
            try:
                if item.scene() is self.scene(): self.scene().removeItem(item)
            except RuntimeError: pass
        self._drawing_items=[]

    def _draw_preview(self, moving=None):
        self._clear_drawing_items()
        if not self._draw_mode or self.metadata is None: return
        pen=QPen(QColor("#ffd54f"),2); pen.setCosmetic(True)
        brush=QBrush(QColor(255,213,79,35))
        points=list(self._draw_points)
        for point in points:
            u,v=self._pixel(point); dot=self.scene().addEllipse(u-4,v-4,8,8,pen,QBrush(QColor("#ffd54f"))); dot.setZValue(20); self._drawing_items.append(dot)
        if not points: return
        if self._draw_mode=="polygon":
            preview=points+([moving] if moving is not None else [])
            if len(preview)>=2:
                pixels=[QPointF(*self._pixel(point)) for point in preview]
                path=QPainterPath(pixels[0])
                for pixel in pixels[1:]: path.lineTo(pixel)
                item=self.scene().addPath(path,pen); item.setZValue(19); self._drawing_items.append(item)
        elif self._draw_mode=="rectangle" and moving is not None:
            a=points[0]; b=moving; corners=(a,LocalPoint(x_m=b.x_m,y_m=a.y_m),b,LocalPoint(x_m=a.x_m,y_m=b.y_m))
            pixels=[QPointF(*self._pixel(point)) for point in corners]
            item=self.scene().addPolygon(QPolygonF(pixels),pen,brush); item.setZValue(19); self._drawing_items.append(item)
        elif self._draw_mode=="circle" and moving is not None:
            a=points[0]; radius=hypot(moving.x_m-a.x_m,moving.y_m-a.y_m); u,v=self._pixel(a); m=self.metadata
            rx=radius/m.east_west_m*m.pixel_width; ry=radius/m.north_south_m*m.pixel_height
            item=self.scene().addEllipse(u-rx,v-ry,2*rx,2*ry,pen,brush); item.setZValue(19); self._drawing_items.append(item)

    def _local(self,u,v):
        m=self.metadata
        return LocalPoint(x_m=pixel_to_local(u,v,m.pixel_width,m.pixel_height,m.east_west_m,m.north_south_m)[0],y_m=pixel_to_local(u,v,m.pixel_width,m.pixel_height,m.east_west_m,m.north_south_m)[1])

    def mousePressEvent(self,event:QMouseEvent):
        if event.button()==Qt.MouseButton.LeftButton and self._draw_mode and self.metadata is not None and not self._space:
            u,v,_,_=self.engineering_from_viewport(event.position().toPoint()); point=self._local(u,v)
            if self._draw_mode=="point": self._complete(LocalGeometry(shape="point",points=(point,)))
            elif self._draw_mode in ("rectangle","circle"):
                self._draw_points.append(point)
                if len(self._draw_points)==2:
                    a,b=self._draw_points
                    if self._draw_mode=="rectangle":
                        geometry=LocalGeometry(shape="rectangle",points=(a,LocalPoint(x_m=b.x_m,y_m=a.y_m),b,LocalPoint(x_m=a.x_m,y_m=b.y_m)))
                    else:
                        geometry=LocalGeometry(shape="circle",points=(a,),radius_m=hypot(b.x_m-a.x_m,b.y_m-a.y_m))
                    self._complete(geometry)
                else: self._draw_preview()
            else:
                self._draw_points.append(point); self._draw_preview()
            event.accept(); return
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event:QMouseEvent):
        if self._draw_mode and self.metadata is not None and not self._space:
            u,v,_,_=self.engineering_from_viewport(event.position().toPoint()); self._draw_preview(self._local(u,v))
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self,event):
        if self._draw_mode=="polygon" and self.metadata is not None:
            u,v,_,_=self.engineering_from_viewport(event.position().toPoint()); point=self._local(u,v)
            if not self._draw_points or self._draw_points[-1]!=point: self._draw_points.append(point)
            try: self._complete(LocalGeometry(shape="polygon",points=tuple(self._draw_points)))
            except ValueError: pass
            event.accept(); return
        super().mouseDoubleClickEvent(event)

    def _complete(self,geometry):
        self.cancel_draw(); self.geometryCompleted.emit(geometry)

    def finish_draw(self):
        if self._draw_mode!="polygon": return False
        if len(self._draw_points)<3: raise ValueError("多边形至少需要三个有效顶点。")
        self._complete(LocalGeometry(shape="polygon",points=tuple(self._draw_points))); return True

    def set_layers(self,populations,targets,selected=None):
        for item in self._overlays:
            try:
                if item.scene() is self.scene(): self.scene().removeItem(item)
            except RuntimeError:
                pass
        self._overlays=[]
        if self.metadata is None: return
        for value in populations:
            self._add_geometry(value.geometry,type_fill(value),QColor(region_color(value)),value.name,
                               selected==('population',value.population_id))
        for value in targets:
            self._add_geometry(value.geometry,type_fill(value),QColor(region_color(value)),value.name,
                               selected==('target',value.target_id),target=True)

    def _pixel(self,point):
        m=self.metadata; return local_to_pixel(point.x_m,point.y_m,m.pixel_width,m.pixel_height,m.east_west_m,m.north_south_m)

    def _add_geometry(self,g,fill,line,label,selected,target=False):
        pen=QPen(line,3.5 if selected else 2); pen.setCosmetic(True)
        if target: pen.setStyle(Qt.PenStyle.DashLine)
        brush=QBrush(fill)
        if g.shape=="point":
            u,v=self._pixel(g.points[0]); anchor=(u,v)
            item=self.scene().addPolygon(QPolygonF([QPointF(u,v-7),QPointF(u+7,v),QPointF(u,v+7),QPointF(u-7,v)]),pen,QBrush(line))
        elif g.shape=="circle":
            u,v=self._pixel(g.points[0]); m=self.metadata
            rx=g.radius_m/m.east_west_m*m.pixel_width; ry=g.radius_m/m.north_south_m*m.pixel_height
            item=self.scene().addEllipse(u-rx,v-ry,2*rx,2*ry,pen,brush); anchor=(u+rx,v)
        else:
            pixels=[self._pixel(point) for point in g.points]; item=self.scene().addPolygon(QPolygonF([QPointF(u,v) for u,v in pixels]),pen,brush); anchor=pixels[0]
        item.setZValue(7 if target else 5)
        text=self.scene().addSimpleText(label); text.setBrush(line);text.setPen(QPen(QColor('white'),.5))
        text.setPos(anchor[0]+6,anchor[1]-17 if target else anchor[1]+6);text.setZValue(9 if target else 6)
        self._overlays.extend((item,text))

    def fit_targets(self):
        if not self._overlays: return self.fit_map()
        rect=self._overlays[0].sceneBoundingRect()
        for item in self._overlays[1:]: rect=rect.united(item.sceneBoundingRect())
        rect.adjust(-20,-20,20,20); self.fitInView(rect,Qt.AspectRatioMode.KeepAspectRatio)

    def set_station_markers(self,wells):
        for item in self._markers:
            try:
                if item.scene() is self.scene(): self.scene().removeItem(item)
            except RuntimeError: pass
        self._markers=[]
        if self.metadata is None: return
        for name,x_m,y_m,is_control in wells:
            u,v=self._pixel(LocalPoint(x_m=x_m,y_m=y_m)); color=QColor("#2878b5") if is_control else QColor("#e45c4f")
            marker=self.scene().addEllipse(u-5,v-5,10,10,QPen(QColor("#ffffff"),0),QBrush(color)); marker.setZValue(8)
            text=self.scene().addSimpleText(name); text.setBrush(QColor("#ffffff")); text.setPos(u+7,v-15); text.setZValue(8); self._markers.extend((marker,text))

    def focus_geometry(self,geometry):
        if self.metadata is None: return
        if geometry.shape=="circle":
            u,v=self._pixel(geometry.points[0]); m=self.metadata; rx=geometry.radius_m/m.east_west_m*m.pixel_width; ry=geometry.radius_m/m.north_south_m*m.pixel_height; rect=self.scene().itemsBoundingRect().adjusted(0,0,0,0); rect.setCoords(u-rx-20,v-ry-20,u+rx+20,v+ry+20)
        else:
            pixels=[QPointF(*self._pixel(point)) for point in geometry.points]; rect=QPolygonF(pixels).boundingRect().adjusted(-20,-20,20,20)
        self.fitInView(rect,Qt.AspectRatioMode.KeepAspectRatio)


class PopulationTargetPage(QWidget):
    """M1-only editor.  It never invokes an M5 calculation."""
    def __init__(self,host,region_page):
        super().__init__(); self.host=host; self.region_page=region_page; self.manager=PopulationTargetManager(host.session)
        self.region=None; self.populations=(); self.targets=(); self.current_population=None; self.current_target=None
        self.population_geometry=None; self.target_geometry=None; self._loading=False; self._population_saved=None; self._target_saved=None
        self._active_region_index=-1; self._last_tab=0; self._saving_population=False; self._saving_target=False
        root=QVBoxLayout(self)
        header=QHBoxLayout(); self.block_label=QLabel("当前区块：—"); self.region_combo=QComboBox(); self.region_combo.currentIndexChanged.connect(self._region_changed); self.map_status=QLabel("区域底图状态：未设置")
        header.addWidget(self.block_label); header.addWidget(QLabel("当前区域")); header.addWidget(self.region_combo,1); header.addWidget(self.map_status); root.addLayout(header)
        self.no_map=QLabel("当前区域尚未设置地图，请先在‘区域与地图’中完成设置。"); self.no_map.setObjectName("Notice"); self.no_map.setWordWrap(True); root.addWidget(self.no_map)
        self.tabs=QTabWidget(); self.tabs.addTab(self._population_tab(),"人口区域"); self.tabs.addTab(self._target_tab(),"敏感目标"); self.tabs.currentChanged.connect(self._subtab_changed); root.addWidget(self.tabs,1)
        self.refresh_context(force=True)

    @property
    def population_dirty(self): return self._population_saved is not None and self._population_signature()!=self._population_saved
    @property
    def target_dirty(self): return self._target_saved is not None and self._target_signature()!=self._target_saved
    @property
    def dirty(self): return self.population_dirty or self.target_dirty

    def _population_tab(self):
        page=QWidget(); box=QVBoxLayout(page); split=QSplitter(Qt.Orientation.Horizontal)
        left=QWidget(); lb=QVBoxLayout(left); lb.addWidget(QLabel("人口区域")); self.population_list=ObjectList("人数"); self.population_list.currentRowChanged.connect(self._select_population); lb.addWidget(self.population_list,1)
        self.new_population_button=_button("绘制多边形",lambda:self._new_population("polygon")); lb.addWidget(self.new_population_button); lb.addWidget(_button("绘制矩形",lambda:self._new_population("rectangle"))); lb.addWidget(_button("绘制圆形",lambda:self._new_population("circle"))); lb.addWidget(_button("编辑范围",self._edit_population)); lb.addWidget(_button("删除区域",self._delete_population)); split.addWidget(left)
        center=QWidget(); cb=QVBoxLayout(center); self.population_map=PopulationMapView(); self.population_map.geometryCompleted.connect(self._population_drawn); cb.addWidget(self.population_map,1); self.population_type_legend=type_legend(); cb.addWidget(self.population_type_legend); cb.addWidget(QLabel("图例：■ 人口区域　● 敏感目标　● 基准井站（蓝）　● 普通井站（红）")); tools=QHBoxLayout(); tools.addWidget(_button("适合窗口",self.population_map.fit_map)); tools.addWidget(_button("恢复视图",self.population_map.original_scale)); tools.addWidget(_button("显示全部目标",self.population_map.fit_targets)); self.population_finish=_button("完成绘制",self._finish_population_draw); self.population_cancel_draw=_button("取消绘制",self._cancel_population_draw); self.population_finish.hide(); self.population_cancel_draw.hide(); tools.addWidget(self.population_finish); tools.addWidget(self.population_cancel_draw); self.population_cursor=QLabel("局部坐标：—"); tools.addWidget(self.population_cursor,1); cb.addLayout(tools); self.population_draw_status=QLabel(""); self.population_draw_status.setObjectName("Notice"); self.population_draw_status.hide(); cb.addWidget(self.population_draw_status); split.addWidget(center)
        form=QWidget(); scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(form); fb=QVBoxLayout(form); group=QGroupBox("人口信息"); ff=QFormLayout(group)
        self.population_name=QLineEdit(); self.population_region_type=type_combo(); self.maximum_people=QLineEdit(); self.daytime_people=QLineEdit(); self.nighttime_people=QLineEdit(); self.population_period=QLineEdit(); self.population_source=QLineEdit(); self.population_notes=QTextEdit(); self.population_notes.setMaximumHeight(75)
        self.population_geometry_label=QLabel("尚未绘制范围"); self.population_area=QLineEdit(); self.population_area.setReadOnly(True); self.maximum_density=QLineEdit(); self.maximum_density.setReadOnly(True); self.day_density=QLineEdit(); self.day_density.setReadOnly(True); self.night_density=QLineEdit(); self.night_density.setReadOnly(True)
        for label,widget in (("人口区域名称",self.population_name),("区域类型",self.population_region_type),("最大同时人数",self.maximum_people),("白天人数（选填）",self.daytime_people),("夜间人数（选填）",self.nighttime_people),("数据年份或代表时期（选填）",self.population_period),("数据来源（选填）",self.population_source),("范围",self.population_geometry_label),("区域面积",self.population_area),("最大人口密度",self.maximum_density),("白天人口密度",self.day_density),("夜间人口密度",self.night_density),("备注（选填）",self.population_notes)): ff.addRow(label,widget)
        fb.addWidget(group); note=QLabel("未标注区域表示暂无人口资料，不代表人口为0。"); note.setObjectName("Notice"); note.setWordWrap(True); fb.addWidget(note); self.population_warning=QLabel(""); self.population_warning.setWordWrap(True); fb.addWidget(self.population_warning)
        actions=QHBoxLayout(); self.save_population_button=_button("保存人口区域",self.save_population); actions.addWidget(self.save_population_button); actions.addWidget(_button("取消",self.cancel_population)); fb.addLayout(actions); fb.addStretch(1); split.addWidget(scroll); split.setSizes((210,650,380)); box.addWidget(split)
        self.population_map.pointHovered.connect(lambda _u,_v,x,y:self.population_cursor.setText(f"局部坐标：X {x:.2f} m，Y {y:.2f} m"))
        for w in (self.population_name,self.maximum_people,self.daytime_people,self.nighttime_people,self.population_period,self.population_source): w.textChanged.connect(self._population_changed)
        self.population_region_type.currentIndexChanged.connect(self._population_changed)
        self.population_notes.textChanged.connect(self._population_changed)
        return page

    def _target_tab(self):
        page=QWidget(); box=QVBoxLayout(page); split=QSplitter(Qt.Orientation.Horizontal)
        left=QWidget(); lb=QVBoxLayout(left); lb.addWidget(QLabel("敏感目标")); self.target_list=ObjectList("防护类别"); self.target_list.currentRowChanged.connect(self._select_target); lb.addWidget(self.target_list,1); lb.addWidget(_button("标记点目标",lambda:self._new_target("point"))); lb.addWidget(_button("绘制面目标",lambda:self._new_target("polygon"))); lb.addWidget(_button("编辑目标",self._edit_target)); lb.addWidget(_button("删除目标",self._delete_target)); split.addWidget(left)
        center=QWidget(); cb=QVBoxLayout(center); self.target_map=PopulationMapView(); self.target_map.geometryCompleted.connect(self._target_drawn); cb.addWidget(self.target_map,1); self.target_type_legend=type_legend(); cb.addWidget(self.target_type_legend); cb.addWidget(QLabel("图例：■ 人口区域　● 敏感目标　● 基准井站（蓝）　● 普通井站（红）")); tools=QHBoxLayout(); tools.addWidget(_button("适合窗口",self.target_map.fit_map)); tools.addWidget(_button("恢复视图",self.target_map.original_scale)); tools.addWidget(_button("显示全部目标",self.target_map.fit_targets)); self.target_finish=_button("完成绘制",self._finish_target_draw); self.target_cancel_draw=_button("取消绘制",self._cancel_target_draw); self.target_finish.hide(); self.target_cancel_draw.hide(); tools.addWidget(self.target_finish); tools.addWidget(self.target_cancel_draw); self.target_cursor=QLabel("局部坐标：—"); tools.addWidget(self.target_cursor,1); cb.addLayout(tools); self.target_draw_status=QLabel(""); self.target_draw_status.setObjectName("Notice"); self.target_draw_status.hide(); cb.addWidget(self.target_draw_status); split.addWidget(center)
        form=QWidget(); scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(form); fb=QVBoxLayout(form); group=QGroupBox("目标信息"); ff=QFormLayout(group)
        self.target_name=QLineEdit(); self.target_region_type=type_combo(); self.target_category=QComboBox(); [self.target_category.addItem(x,x) for x in M5_TARGET_CATEGORIES+("其他",)]; self.other_category=QLineEdit(); self.target_height=QLineEdit("1.5"); self.target_capacity=QLineEdit(); self.target_inclusion=QComboBox(); [self.target_inclusion.addItem(label,key) for key,label in INCLUSION_LABELS.items()]; self.target_source=QLineEdit(); self.target_notes=QTextEdit(); self.target_notes.setMaximumHeight(75); self.target_geometry_label=QLabel("尚未标记目标")
        for label,widget in (("目标名称",self.target_name),("区域类型",self.target_region_type),("目标类别",self.target_category),("其他类别说明",self.other_category),("评价高度（m）",self.target_height),("人数或容纳人数（选填）",self.target_capacity),("人数统计方式",self.target_inclusion),("位置或范围",self.target_geometry_label),("数据来源（选填）",self.target_source),("备注（选填）",self.target_notes)): ff.addRow(label,widget)
        fb.addWidget(group); self.target_notice=QLabel("目标类别沿用现有风险评价分类；“其他”不会自动转换为正式风险类别。"); self.target_notice.setWordWrap(True); fb.addWidget(self.target_notice); actions=QHBoxLayout(); self.save_target_button=_button("保存目标",self.save_target); actions.addWidget(self.save_target_button); actions.addWidget(_button("取消",self.cancel_target)); fb.addLayout(actions); fb.addStretch(1); split.addWidget(scroll); split.setSizes((210,650,380)); box.addWidget(split)
        self.target_map.pointHovered.connect(lambda _u,_v,x,y:self.target_cursor.setText(f"局部坐标：X {x:.2f} m，Y {y:.2f} m"))
        for w in (self.target_name,self.other_category,self.target_height,self.target_capacity,self.target_source): w.textChanged.connect(self._target_changed)
        self.target_region_type.currentIndexChanged.connect(self._target_changed)
        self.target_category.currentIndexChanged.connect(self._target_changed); self.target_inclusion.currentIndexChanged.connect(self._target_changed); self.target_notes.textChanged.connect(self._target_changed)
        return page

    def _guard(self):
        if not self.dirty: return True
        detail=self.change_details(); box=QMessageBox(self); box.setWindowTitle("未保存修改")
        box.setText("人口与敏感目标尚未保存：\n"+detail["subject"]+"："+"、".join(detail["fields"]))
        save=box.addButton("保存并继续",QMessageBox.ButtonRole.AcceptRole)
        discard=box.addButton("放弃修改",QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消",QMessageBox.ButtonRole.RejectRole); box.exec()
        if box.clickedButton() is save:
            if self.population_dirty and self.save_population() not in {"saved","no_change"}: return False
            if self.target_dirty and self.save_target() not in {"saved","no_change"}: return False
            return True
        if box.clickedButton() is discard:
            self.discard_changes(); return True
        return False

    def change_details(self):
        fields=[]; subjects=[]
        if self.population_dirty:
            current=self._population_signature(); saved=self._population_saved
            labels=("人口区域名称","最大同时人数","白天人数","夜间人数","数据年份或代表时期","数据来源","备注","人口区域范围","区域类型")
            fields.extend(label for index,label in enumerate(labels) if saved is None or current[index]!=saved[index])
            subjects.append(self.population_name.text().strip() or (self.current_population.name if self.current_population else "新增人口区域"))
        if self.target_dirty:
            current=self._target_signature(); saved=self._target_saved
            labels=("目标名称","目标类别","其他类别说明","评价高度","人数或容纳人数","人数统计方式","数据来源","备注","敏感目标位置或范围","区域类型")
            fields.extend(label for index,label in enumerate(labels) if saved is None or current[index]!=saved[index])
            subjects.append(self.target_name.text().strip() or (self.current_target.name if self.current_target else "新增敏感目标"))
        return {"section":"人口与敏感目标","subject":"、".join(subjects) or "当前资料","fields":list(dict.fromkeys(fields)) or ["人口或敏感目标资料"]}

    def discard_changes(self):
        if self.population_dirty: self.cancel_population()
        if self.target_dirty: self.cancel_target()

    def guard(self): return self._guard()

    def _subtab_changed(self,index):
        leaving_dirty=(self._last_tab==0 and self.population_dirty) or (self._last_tab==1 and self.target_dirty)
        if not self._loading and leaving_dirty and not self._guard():
            self.tabs.blockSignals(True); self.tabs.setCurrentIndex(self._last_tab); self.tabs.blockSignals(False); return
        self._last_tab=index; self._update_maps()

    def refresh_context(self,*,force=False):
        if self.dirty and not force: return
        previous=self.region_combo.currentData(); self._loading=True
        self.region_combo.clear()
        try:
            for ref,name,_state in self.region_page.manager.list_regions(): self.region_combo.addItem(name,ref)
            if previous is not None:
                for i in range(self.region_combo.count()):
                    if self.region_combo.itemData(i)==previous: self.region_combo.setCurrentIndex(i); break
        except Exception as error: self._show_error(error)
        finally: self._loading=False
        self._region_changed(self.region_combo.currentIndex())

    def _region_changed(self,_index):
        if self._loading: return
        if self.dirty and not self._guard():
            self.region_combo.blockSignals(True); self.region_combo.setCurrentIndex(self._active_region_index); self.region_combo.blockSignals(False); return
        ref=self.region_combo.currentData(); self.region=None; self.populations=(); self.targets=()
        if ref is None:
            self.no_map.show(); self.map_status.setText("区域底图状态：未设置"); self.population_map.clear_map(); self.target_map.clear_map(); self._reload_lists(); update_type_legend(self.population_type_legend); update_type_legend(self.target_type_legend); return
        try:
            self.region=self.region_page.manager.get_region(ref); region_id,region_version=self._region_identity(); self.populations=self.manager.list_population(region_id,region_version); self.targets=self.manager.list_targets(region_id,region_version)
            self.block_label.setText("当前区块："+(self.host.session.document.name if self.host.session.document else "—")); self.map_status.setText("区域底图状态：已设置"); self.no_map.hide()
            wells=tuple((w.payload()["well_name"],w.payload()["x_m"],w.payload()["y_m"],w.ref.record_id==self.region.metadata.control_well_id) for w in self.region_page.manager.list_wells(ref.record_id))
            for view in (self.population_map,self.target_map): view.set_map(self.region.map_path,self.region.metadata); view.set_station_markers(wells)
            self._active_region_index=self.region_combo.currentIndex()
        except Exception as error: self._show_error(error); self.no_map.show()
        self._reload_lists(); self._update_maps(); self.cancel_population(); self.cancel_target()

    def _reload_lists(self):
        self.population_list.clear(); self.target_list.clear()
        for item in self.populations: self.population_list.add_record(item,item.maximum_people)
        for item in self.targets: self.target_list.add_record(item,item.category)


    def _update_maps(self):
        selected=("population",self.current_population.population_id) if self.current_population else (("target",self.current_target.target_id) if self.current_target else None)
        for view in (self.population_map,self.target_map): view.set_layers(self.populations,self.targets,selected)
        for legend in (self.population_type_legend,self.target_type_legend): update_type_legend(legend,self.populations,self.targets)

    def _new_population(self,shape):
        if self.region is None: return self._show_error(ValueError("请先选择已设置底图的区域"))
        if self.population_dirty and not self._guard(): return
        self.current_population=None; self.population_geometry=None; self._clear_population(); self.population_map.begin_draw(shape); self._set_population_drawing(True,shape)

    def _edit_population(self):
        if self.current_population: self.population_map.begin_draw(self.current_population.geometry.shape); self._set_population_drawing(True,self.current_population.geometry.shape)
    def _population_drawn(self,g):
        self._set_population_drawing(False); self.population_geometry=g; self.population_geometry_label.setText(self._geometry_text(g)); self._population_changed(); self._update_population_calculations(); self._update_maps(); self.population_map._add_geometry(g,type_fill(self.population_region_type.currentData()),QColor(region_color(self.population_region_type.currentData())),"正在编辑的人口区域",True)

    def _set_population_drawing(self,active,shape=None):
        self.population_finish.setVisible(active and shape=="polygon"); self.population_cancel_draw.setVisible(active); self.population_draw_status.setVisible(active)
        if active:
            text={"polygon":"依次点击顶点；移动鼠标可预览下一条边，至少三个顶点后点击“完成绘制”。","rectangle":"点击一个角点，移动鼠标预览边框，再点击对角点完成。","circle":"点击圆心，移动鼠标预览轮廓，再点击确定半径。"}[shape]
            self.population_draw_status.setText(text); self.population_geometry_label.setText(text)
        else: self.population_draw_status.clear()
    def _finish_population_draw(self):
        try: self.population_map.finish_draw()
        except ValueError as error: self._show_error(error)
    def _cancel_population_draw(self):
        self.population_map.cancel_draw(); self._set_population_drawing(False); self.population_geometry_label.setText("已取消绘制"); self._update_maps()
    def _population_changed(self,*_):
        self._update_population_calculations(); self.save_population_button.setEnabled(self.population_dirty and self.region is not None)
        if not self._loading: self.region_page._refresh_header(); self.host.refresh()
    def _population_signature(self): return (self.population_name.text(),self.maximum_people.text(),self.daytime_people.text(),self.nighttime_people.text(),self.population_period.text(),self.population_source.text(),self.population_notes.toPlainText(),self.population_geometry,self.population_region_type.currentData())
    def _clear_population(self):
        select_type(self.population_region_type,"other")
        for w in (self.population_name,self.maximum_people,self.daytime_people,self.nighttime_people,self.population_period,self.population_source,self.population_area,self.maximum_density,self.day_density,self.night_density): w.clear()
        self.population_notes.clear(); self.population_geometry_label.setText("尚未绘制范围"); self.population_warning.clear(); self._population_saved=self._population_signature(); self._population_changed()
    def cancel_population(self): self.current_population=None; self.population_geometry=None; self.population_map.cancel_draw(); self._set_population_drawing(False); self._clear_population(); self._update_maps()
    def _select_population(self,row):
        if self._loading or row<0: return
        if self.population_dirty and not self._guard(): return
        value=self.population_list.item(row).data(Qt.ItemDataRole.UserRole); self.current_population=value; self.population_geometry=value.geometry; select_type(self.population_region_type,value.region_type)
        for edit,text in ((self.population_name,value.name),(self.maximum_people,str(value.maximum_people)),(self.daytime_people,"" if value.daytime_people is None else str(value.daytime_people)),(self.nighttime_people,"" if value.nighttime_people is None else str(value.nighttime_people)),(self.population_period,value.representative_period or ""),(self.population_source,value.data_source or "")): edit.setText(text)
        self.population_notes.setPlainText(value.notes or ""); self.population_geometry_label.setText(self._geometry_text(value.geometry)); self._population_saved=self._population_signature(); self._population_changed(); self._update_maps(); self.population_map.focus_geometry(value.geometry)

    def _update_population_calculations(self):
        area=self.population_geometry.area_m2 if self.population_geometry else 0.0; self.population_area.setText(f"{area:.2f} m²" if area else "—")
        def density(edit):
            try: return f"{int(edit.text())/area:.6g} 人/m²" if area and edit.text().strip().isdigit() else "—"
            except Exception: return "—"
        self.maximum_density.setText(density(self.maximum_people)); self.day_density.setText(density(self.daytime_people)); self.night_density.setText(density(self.nighttime_people))

    def save_population(self):
        if self._saving_population: return "saving"
        if not self.population_dirty: return "no_change"
        if self.current_population and self.current_population.state=="used" and not self._confirm_used(): return "cancelled"
        self._saving_population=True; self.save_population_button.setEnabled(False)
        try:
            if self.region is None or self.population_geometry is None: raise ValueError("请先选择区域并绘制人口范围")
            maximum=_integer(self.maximum_people,"最大同时人数"); day=_integer(self.daytime_people,"白天人数",optional=True); night=_integer(self.nighttime_people,"夜间人数",optional=True)
            overlap=any(item.population_id!=(self.current_population.population_id if self.current_population else None) and geometries_overlap(self.population_geometry,item.geometry) for item in self.populations)
            old=self.current_population
            region_id,region_version=self._region_identity()
            value=self.manager.save_population(region_id=region_id,region_version=region_version,name=self.population_name.text(),geometry=self.population_geometry,maximum_people=maximum,daytime_people=day,nighttime_people=night,representative_period=self.population_period.text(),data_source=self.population_source.text(),notes=self.population_notes.toPlainText(),region_type=self.population_region_type.currentData(),population_id=old.population_id if old else None,version=old.version if old else None,expected_etag=old.etag if old else None)
            self.current_population=value; self._population_saved=self._population_signature(); self.population_warning.setText("该人口区域与已有区域存在重叠，请确认人数是否重复统计。" if overlap else "人口区域已保存。"); self._refresh_records(); return "saved"
        except Exception as error: self._show_error(error); return "failed"
        finally: self._saving_population=False; self._population_changed()

    def _delete_population(self):
        if not self.current_population: return
        if QMessageBox.question(self,"删除人口区域","确定删除当前人口区域？",QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes: return
        try: self.manager.delete_population(self.current_population.population_id,self.current_population.version); self.current_population=None; self._refresh_records(); self.cancel_population()
        except Exception as error: self._show_error(error)

    def _new_target(self,shape):
        if self.region is None: return self._show_error(ValueError("请先选择已设置底图的区域"))
        if self.target_dirty and not self._guard(): return
        self.current_target=None; self.target_geometry=None; self._clear_target(); self.target_map.begin_draw(shape); self._set_target_drawing(True,shape)
    def _edit_target(self):
        if self.current_target: self.target_map.begin_draw(self.current_target.geometry.shape); self._set_target_drawing(True,self.current_target.geometry.shape)
    def _target_drawn(self,g):
        self._set_target_drawing(False); self.target_geometry=g; self.target_geometry_label.setText(self._geometry_text(g)); self._target_changed(); self._update_maps(); self.target_map._add_geometry(g,type_fill(self.target_region_type.currentData()),QColor(region_color(self.target_region_type.currentData())),"正在编辑的敏感目标",True,target=True)

    def _set_target_drawing(self,active,shape=None):
        self.target_finish.setVisible(active and shape=="polygon"); self.target_cancel_draw.setVisible(active); self.target_draw_status.setVisible(active)
        if active:
            text="点击地图标记目标。" if shape=="point" else "依次点击边界顶点；移动鼠标可预览下一条边，至少三个顶点后点击“完成绘制”。"
            self.target_draw_status.setText(text); self.target_geometry_label.setText(text)
        else: self.target_draw_status.clear()
    def _finish_target_draw(self):
        try: self.target_map.finish_draw()
        except ValueError as error: self._show_error(error)
    def _cancel_target_draw(self):
        self.target_map.cancel_draw(); self._set_target_drawing(False); self.target_geometry_label.setText("已取消绘制"); self._update_maps()
    def _target_changed(self,*_):
        self.other_category.setVisible(self.target_category.currentData()=="其他"); self.save_target_button.setEnabled(self.target_dirty and self.region is not None)
        if not self._loading: self.region_page._refresh_header(); self.host.refresh()
    def _target_signature(self): return (self.target_name.text(),self.target_category.currentData(),self.other_category.text(),self.target_height.text(),self.target_capacity.text(),self.target_inclusion.currentData(),self.target_source.text(),self.target_notes.toPlainText(),self.target_geometry,self.target_region_type.currentData())
    def _clear_target(self):
        select_type(self.target_region_type,"other")
        self.target_name.clear(); self.target_category.setCurrentIndex(0); self.other_category.clear(); self.target_height.setText("1.5"); self.target_capacity.clear(); self.target_inclusion.setCurrentIndex(0); self.target_source.clear(); self.target_notes.clear(); self.target_geometry_label.setText("尚未标记目标"); self._target_saved=self._target_signature(); self._target_changed()
    def cancel_target(self): self.current_target=None; self.target_geometry=None; self.target_map.cancel_draw(); self._set_target_drawing(False); self._clear_target(); self._update_maps()
    def _select_target(self,row):
        if self._loading or row<0: return
        if self.target_dirty and not self._guard(): return
        value=self.target_list.item(row).data(Qt.ItemDataRole.UserRole); self.current_target=value; self.target_geometry=value.geometry; select_type(self.target_region_type,value.region_type)
        self.target_name.setText(value.name); self.target_category.setCurrentIndex(self.target_category.findData(value.category)); self.other_category.setText(value.other_category_description or ""); self.target_height.setText(f"{value.evaluation_height_m:g}"); self.target_capacity.setText("" if value.capacity_people is None else str(value.capacity_people)); self.target_inclusion.setCurrentIndex(self.target_inclusion.findData(value.population_inclusion)); self.target_source.setText(value.data_source or ""); self.target_notes.setPlainText(value.notes or ""); self.target_geometry_label.setText(self._geometry_text(value.geometry)); self._target_saved=self._target_signature(); self._target_changed(); self._update_maps(); self.target_map.focus_geometry(value.geometry)
    def save_target(self):
        if self._saving_target: return "saving"
        if not self.target_dirty: return "no_change"
        if self.current_target and self.current_target.state=="used" and not self._confirm_used(): return "cancelled"
        self._saving_target=True; self.save_target_button.setEnabled(False)
        try:
            if self.region is None or self.target_geometry is None: raise ValueError("请先选择区域并标记敏感目标")
            old=self.current_target
            region_id,region_version=self._region_identity()
            value=self.manager.save_target(region_id=region_id,region_version=region_version,name=self.target_name.text(),geometry=self.target_geometry,category=self.target_category.currentData(),other_category_description=self.other_category.text(),evaluation_height_m=_number(self.target_height,"评价高度"),capacity_people=_integer(self.target_capacity,"人数或容纳人数",optional=True),population_inclusion=self.target_inclusion.currentData(),data_source=self.target_source.text(),notes=self.target_notes.toPlainText(),region_type=self.target_region_type.currentData(),target_id=old.target_id if old else None,version=old.version if old else None,expected_etag=old.etag if old else None)
            self.current_target=value; self._target_saved=self._target_signature(); self.target_notice.setText("敏感目标已保存。"); self._refresh_records(); return "saved"
        except Exception as error: self._show_error(error); return "failed"
        finally: self._saving_target=False; self._target_changed()
    def _delete_target(self):
        if not self.current_target: return
        if QMessageBox.question(self,"删除敏感目标","确定删除当前敏感目标？",QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes: return
        try: self.manager.delete_target(self.current_target.target_id,self.current_target.version); self.current_target=None; self._refresh_records(); self.cancel_target()
        except Exception as error: self._show_error(error)

    def _refresh_records(self):
        region_id,region_version=self._region_identity(); self.populations=self.manager.list_population(region_id,region_version); self.targets=self.manager.list_targets(region_id,region_version); self._loading=True; self._reload_lists(); self._loading=False; self._update_maps()

    def _region_identity(self):
        if self.region is None or self.host.session.document is None:
            raise ValueError("请先选择当前区域")
        aggregate=self.region_page.manager.loaded.get((self.host.session.document.workspace_id,self.region.project.ref))
        if aggregate is None:
            raise ValueError("当前区域资料尚未正确加载")
        return aggregate.aggregate_id,aggregate.version

    def _confirm_used(self):
        box=QMessageBox(self); box.setWindowTitle("保存资料"); box.setText("该资料已经用于计算，本次修改将另存，不影响原有计算结果。"); proceed=box.addButton("继续保存",QMessageBox.ButtonRole.AcceptRole); box.addButton("取消",QMessageBox.ButtonRole.RejectRole); box.exec(); return box.clickedButton() is proceed

    @staticmethod
    def _geometry_text(g):
        names={"point":"点目标","polygon":"多边形","rectangle":"矩形","circle":"圆形"}
        return f"{names[g.shape]}｜面积 {g.area_m2:.2f} m²" if g.area_m2 else names[g.shape]

    def _show_error(self,error):
        if isinstance(error,ValidationError): message="；".join(item["msg"].replace("Value error, ","") for item in error.errors())
        elif isinstance(error,M1UiError): message=error.message
        else: message=str(error)
        self.host.session.notify(2,"population_target_input",message); self.host.refresh()


__all__=["PopulationMapView","PopulationTargetPage"]
