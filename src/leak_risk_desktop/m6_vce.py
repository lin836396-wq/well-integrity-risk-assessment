"""V0.1 lazy VCE map: frozen TNO peak side-on overpressure on ground."""
from __future__ import annotations

from .m6_jet_fire import JetFirePage
from .vce_field import VceFieldStore
from modules.module4_fire_explosion.contracts import VceInputSnapshot, VceResult


class VcePage(JetFirePage):
    """Display direct and frozen M3-linked VCE without reshaping the blast field."""

    store_type = VceFieldStore
    model = "vce"
    label = "蒸气云爆炸"
    source_label = "等效爆炸中心"
    plane_text = "0 m（D09平坦地面，非海拔）\n等效爆炸中心高度也必须为0 m。"
    intro = "选择已完成的VCE结果；显示正相峰值侧向表超压，不是反射超压或浓度场。"
    values_key = "values_kpa"
    thresholds_key = "thresholds_kpa"
    display_unit = "kPa"
    quantity_title = "超压"
    cmap = "magma"
    colorbar_label = "正相峰值侧向表超压 kPa（对数）"
    impact_reference = '等效爆炸中心'
    impact_attributes = {
        'minor':'minor_injury_radius_m',
        'severe':'severe_injury_radius_m',
        'fatal':'fatality_radius_m',
    }

    def __init__(self,host):
        self.projection=None;self._projection_geometry=None
        super().__init__(host)
        from .map_hover import MapHover
        from .vce_hover import VceQuery
        self.map_hover=MapHover(self.canvas)
        for label in self.findChildren(__import__('PySide6.QtWidgets',fromlist=['QLabel']).QLabel):
            if '中键平移' in label.text():label.setText('悬停读数｜单击保留｜滚轮缩放｜中键平移')
        self.hover_query=VceQuery()
        from PySide6.QtWidgets import QCheckBox,QLabel
        self.show_flammable=QCheckBox('显示可燃云');self.show_flammable.setChecked(True)
        self.show_flammable.setToolTip('显示本次三维可燃区间在水平面的投影估计，不是地面浓度切片。')
        self.projection_note=QLabel('');self.projection_note.setWordWrap(True)
        panel=self._controls_scroll.widget().layout()
        from PySide6.QtWidgets import QPushButton
        self.clear_readings=QPushButton('清除标注');self.clear_readings.clicked.connect(self.map_hover.clear)
        panel.addWidget(self.clear_readings)
        self.map_hover.binding=lambda:id(self.field)
        panel.insertWidget(0,self.show_flammable);panel.insertWidget(1,self.projection_note)
        self.show_flammable.toggled.connect(lambda:self.draw())

    def reset(self):
        self.clear_hover()
        self.projection=None;self._projection_geometry=None
        document=self.host.session.document
        if (None if document is None else document.workspace_id)!=self._owner:
            self.show_flammable.setChecked(True)
        self.projection_note.clear();self.show_flammable.setEnabled(False)
        super().reset()

    def select_result(self,*args,**kwargs):
        self.clear_hover()
        self.projection=None;self._projection_geometry=None
        self.projection_note.clear();self.show_flammable.setEnabled(False)
        super().select_result(*args,**kwargs)

    def clear_hover(self):
        if hasattr(self,'map_hover'):
            from .vce_hover import VceQuery
            self.map_hover.popup.hide();self.hover_query=VceQuery()

    def prepare_hover(self):
        if hasattr(self,'map_hover') and self.hover_query.field is not self.field:
            from .vce_hover import VceQuery
            self.map_hover.popup.hide()
            self.hover_query=VceQuery(self.field,self._snapshot,self._native_result)

    def draw(self,reset=False):
        if hasattr(self,'map_hover'):
            self.map_hover.popup.hide();self.prepare_hover()
        super().draw(reset)

    def move(self,event):
        self.map_hover.update(event,getattr(self,'ax',None),self.hover_query.text,
                              active=self._pan is None and self.context is not None)
        # Preserve the existing pan path without enabling the experimental
        # tooltip branch or adding another motion event connection.
        if self._pan is not None:super().move(event)

    def press(self,event):
        self.map_hover.popup.hide();super().press(event)

    def zoom(self,event):
        self.map_hover.popup.hide();super().zoom(event)

    def hideEvent(self,event):
        self.clear_hover();super().hideEvent(event)

    def showEvent(self,event):
        self.prepare_hover();super().showEvent(event)

    def draw_additional_layers(self,ax):
        if self.request is None:return
        from matplotlib.collections import PolyCollection,LineCollection
        from matplotlib.patches import Patch
        from matplotlib.lines import Line2D
        handles=[Line2D([],[],marker='*',color='#25ccec',linestyle='',label='等效爆炸中心')]
        if self.request['kind']=='link':
            source=self.request['inputs']['snapshot'];point=(source['source_x_m'],source['source_y_m'])
            ax.scatter(*point,marker='o',s=65,color='#f97316',edgecolor='black',zorder=6)
            ax.annotate('泄漏点',point,xytext=(7,-15),textcoords='offset points',fontproperties=self.font,zorder=6)
            handles.append(Line2D([],[],marker='o',color='#f97316',linestyle='',label='泄漏点（M3源位置）'))
        if self.projection is not None and self.show_flammable.isChecked():
            polygons,edges=self._projection_geometry
            ax.add_collection(PolyCollection(polygons,facecolors='#ef2929',edgecolors='none',alpha=.16,zorder=2.5))
            ax.add_collection(LineCollection(edges,colors='#ed2024',linewidths=1.5,zorder=3.5))
            handles.append(Patch(facecolor='#ef2929',edgecolor='#ed2024',alpha=.6,label='可燃云水平投影'))
        legend=ax.legend(handles=handles,
                         prop=self.font,loc='upper right')
        legend.set_in_layout(False)

    def accept_request(self, request):
        return (request.get("kind"), request.get("model")) in {
            ("m4", "vce"),
            ("link", "steady_vce"),
        }

    def source_point(self):
        """Direct and linked requests store the same explicit VCE centre differently."""
        values = self.request["inputs"] if self.request["kind"] == "m4" else self.request["options"]
        return values["source_x_m" if self.request["kind"] == "m4" else "explosion_source_x_m"], values[
            "source_y_m" if self.request["kind"] == "m4" else "explosion_source_y_m"
        ]

    def describe(self, snapshot: VceInputSnapshot, native: VceResult) -> str:
        task = self.results.currentData()
        self.projection,note,self._projection_geometry=self.store.load_projection(task,self.request)
        self.show_flammable.setEnabled(self.projection is not None)
        if self.projection is not None:
            p=self.projection
            note=(f'可燃云水平投影\nVs={p["total_flammable_volume_m3"]:.6g} m³；'
                  f'LFL/UFL={p["lfl_vol_percent"]:.5g}/{p["ufl_vol_percent"]:.5g} vol%\n'+note)
            if p['boundary_completeness_status']=='possibly_truncated':note+='\n注意：原计算域可能截断可燃云。'
        self.projection_note.setText(note)
        source = self.store.source_metadata(task, self.request, snapshot, native)
        upstream = source.get("upstream_boundary_status")
        if upstream == "possibly_truncated":
            link_note = "上游可燃云计算域可能截断；本超压图不消除该限制。"
        elif source["route"] == "m3_steady_gaussian_link":
            link_note = "上游仅在继承网格采样边界未命中；不代表无限空间完整包络。"
        else:
            link_note = "独立VCE输入不声明模块3可燃云边界完整性。"
        partial=getattr(native,'partial_vce',None)
        status=''
        if partial:
            point_names={p['point_id']:p.get('name',p['point_id']) for p in self.request.get('metadata',{}).get('evaluation_points',[])}
            status='部分结果可用（不是完整后果，不能用于风险计算）\n'+'\n'.join(
                f'{r["name"]} {r["threshold_kpa"]:g} kPa：'+(f'{r["radius_m"]:.6g} m' if r['status']=='valid' else r['reason']) for r in partial['thresholds'])+'\n'
            status+='\n'.join(f'评价点 {point_names.get(p["point_id"],p["point_id"])}：'+(f'{p["value"]/1000:.6g} kPa' if p['status']=='valid' else p['reason']) for p in partial['evaluation_points'])+'\n'
        detail=status+(
            f'原计算：{self.request["metadata"].get("name", "蒸气云爆炸")}\n'
            f'来源：{source["route_label"]}\n'
            f'等效爆炸中心：({snapshot.source_x_m:g}, {snapshot.source_y_m:g}, 0) m（采用原VCE输入；不代表真实点火点）\n'
            f'可燃体积：{native.flammable_volume_m3:.6g} m³；爆炸强度R0={native.r0}\n'
            f'Sachs尺度：{native.sachs_length_scale_m:.6g} m；TNO数据：{native.tno_dataset_version}\n'
            '物理量：正相峰值侧向表表压（gauge），Pa原值仅在显示时换算为kPa；不是反射超压或瞬时时序。\n'
            '距离为地面点到明确爆炸中心投影的水平半径；不沿风向拉伸，不使用浓度场形状。\n'
            f'{link_note}\n'
            'TNO曲线近场/远场域外点保持未知；内测筛查，不补零、不外推。'
        )
        from .vce_hover import VceQuery
        detail+='\n'+VceQuery().details()
        self.host.publish_detail_message(6,'VCE结果详情',detail)
        if partial:
            return '部分结果可用；无法确定的伤害半径已在摘要中标明，详细来源和模型限制见消息。'
        return '结果已加载；详细计算来源、距离定义和模型限制见消息。'

    def impact_distances(self,native):
        partial=getattr(native,'partial_vce',None)
        if not partial:return super().impact_distances(native)
        by_field={row['field']:row for row in partial['thresholds']}
        fields={'minor':'minor_injury_kpa','severe':'severe_injury_kpa','fatal':'fatality_kpa'}
        result={}
        for key,field in fields.items():
            row=by_field[field]
            result[key]=(row['radius_m'],None) if row['status']=='valid' else (None,row['reason'])
        return result

    def show_state(self):
        super().show_state()
        if self.request:
            from .vce_center_state import stale_reason
            changed=stale_reason(self.store.runs,self.results.currentData())
            if changed:self.notice.setText(changed+' 当前场为旧输入派生图。 '+self.notice.text())
        if getattr(self._native_result,'partial_vce',None):
            self.notice.setText('部分结果可用：Vs、可燃云投影和有效超压保留；不可求的伤害半径不作图、不外推。 '+self.notice.text())
