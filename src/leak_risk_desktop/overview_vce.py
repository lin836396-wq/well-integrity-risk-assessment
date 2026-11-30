from .map_layout import map_axes, metric, map_colorbar, colorbar_axis
"""Explicit, read-only VCE source for the existing overview pressure layer."""
import logging
import numpy as np
from PySide6.QtWidgets import QGroupBox, QVBoxLayout, QComboBox, QLabel
from .vce_hover import VceQuery
from .vce_field import VceFieldStore


class OverviewVce:
    def __init__(self, page, layout):
        self.page=page;self.store=None;self.field=None;self.snapshot=None;self.native=None
        self.query=VceQuery()
        group=QGroupBox('VCE超压结果');box=QVBoxLayout(group)
        self.sources=QComboBox();box.addWidget(self.sources)
        self.notice=QLabel('仅查询已保存的二维超压场；请明确选择结果。')
        self.notice.setWordWrap(True);box.addWidget(self.notice);layout.addWidget(group)
        self.sources.currentIndexChanged.connect(self.select)

    def clear(self):
        self.page.concentration_popup.hide()
        self.field=None;self.snapshot=None;self.native=None;self.query=VceQuery();self.store=None
        self.sources.blockSignals(True);self.sources.clear();self.sources.addItem('请选择VCE结果',None);self.sources.blockSignals(False)
        self.notice.setText('仅查询已保存的二维超压场；请明确选择结果。')

    def reload(self):
        self.clear();p=self.page
        if p.context is None or not p.host.session.path:return
        from .latest_results import daily_rows,state_text
        self.store=VceFieldStore(p.host.trial_runs())
        self.sources.blockSignals(True)
        try:
            for task,request,state in daily_rows(self.store.runs):
                meta=request.get('metadata',{})
                if ((request.get('kind'),request.get('model')) in (('m4','vce'),('link','steady_vce')) and
                        (meta.get('region_id'),meta.get('region_version'))==(p.context.region_id,p.context.version)):
                    self.sources.addItem(meta.get('name','VCE')+' · '+request['created_at'][:19]+' · '+state_text(state),task)
            old=p.preferences.selected_task(p.region_key+':vce') if p.preferences else None
            self.sources.setCurrentIndex(max(0,self.sources.findData(old)))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            # A damaged catalogue is not an empty successful result. Keep the
            # reason visible and leave no old field available for querying.
            self.clear()
            logging.getLogger(__name__).exception('Overview VCE catalogue rejected')
            self.notice.setText('VCE结果目录无法完整读取：'+str(exc))
            return
        finally:self.sources.blockSignals(False)
        self.select(persist=False,redraw=False)

    def select(self,*_,persist=True,redraw=True):
        p=self.page;p.concentration_popup.hide()
        self.field=None;self.snapshot=None;self.native=None;self.query=VceQuery()
        task=self.sources.currentData()
        self.notice.setText('请选择VCE结果；不自动借用其他事故的场。')
        if task is not None and self.store is not None and p.context is not None:
            try:
                _,self.snapshot,self.native,_=self.store.verify(task,p.context)
                settings=self.store.selected_settings(task,p.context)
                self.field=self.store.load(task,p.context,settings)
                self.query=VceQuery(self.field,self.snapshot,self.native)
                self.notice.setText('已读取原结果的0 m地面峰值超压场；当前图层选择“超压”时查询。' if self.field is not None else
                                    '当前结果未保存二维超压场，不能由伤害半径查询任意位置。可在VCE超压地面场页面查看原结果。')
            except (OSError,ValueError,KeyError,TypeError) as exc:
                self.field=None;self.query=VceQuery()
                logging.getLogger(__name__).exception('Overview VCE saved field rejected')
                self.notice.setText('超压场无法核验：'+str(exc))
        if persist:
            if p.preferences:
                p.preferences.set_selected_task(p.region_key+':vce',task);p.preferences.save()
            p.opacity_layer.setCurrentIndex(p.opacity_layer.findData('overpressure'))
        p.update_controls()
        if redraw:p.redraw()

    def prepare_query(self):
        if self.query.field is not self.field:self.query=VceQuery(self.field,self.snapshot,self.native)

    def draw(self,ax,opacity,contours,labels):
        if self.field is None or opacity<=0:return
        p=self.page;f=self.field
        from matplotlib.colors import LogNorm
        from .jet_display import JetAlphaMesh,display_colour_map,colour_map,contour_envelope
        from matplotlib.cm import ScalarMappable
        values=np.ma.masked_invalid(f['values_kpa']);good=values.compressed();good=good[good>0]
        if not good.size:return
        x,y=np.meshgrid(f['x_m'],f['y_m'])
        # The saved VCE field may extend beyond the raster. Reuse the frame's
        # calibrated affine scale, including outside-raster coordinates; the
        # pressure query still rejects points outside the saved field/domain.
        frame=p.context.frame
        xd=(x-frame.xmin)/(frame.xmax-frame.xmin)*frame.pixel_width
        yd=(y-frame.ymin)/(frame.ymax-frame.ymin)*frame.pixel_height
        minimum=max(float(good.min()),1e-12);maximum=max(float(good.max()),minimum*(1+1e-12))
        norm=LogNorm(vmin=minimum,vmax=maximum)
        key=f'vce:{p.context.region_id}:{p.context.version}:{self.sources.currentData()}'
        palette=p.preferences.jet_palettes.get(key,'red_blue') if p.preferences else 'red_blue'
        threshold=min(f['thresholds_kpa']) if f['thresholds_kpa'] else minimum
        mesh=JetAlphaMesh(np.stack((xd,yd),axis=-1),array=values,shading='gouraud',
                         cmap=display_colour_map(palette,norm,threshold,opacity),norm=norm,zorder=2)
        ax.add_collection(mesh,autolim=False)
        envelope=contour_envelope(xd[0,:],yd[:,0],values,threshold)
        if envelope is None or not len(envelope.vertices):mesh.set_visible(False)
        else:mesh.set_clip_path(envelope,ax.transData)
        p.result_artists['overpressure']=mesh;p.result_opacity['overpressure']=opacity
        bar=map_colorbar(p.fig,ScalarMappable(norm=norm,cmap=colour_map(palette)))
        bar.set_label('VCE正相峰值侧向表超压（kPa）',fontproperties=p.font);bar.minorticks_off()
        levels=sorted(t for t in f['thresholds_kpa'] if values.min()<t<values.max())
        if contours and levels:
            from matplotlib import patheffects
            lines=ax.contour(xd,yd,values,levels=levels,colors='white',linewidths=1.4,corner_mask=False,zorder=3)
            lines.set_path_effects([patheffects.Stroke(linewidth=3,foreground='#17212b'),patheffects.Normal()])
            p.result_contours['overpressure']=lines
            if labels:ax.clabel(lines,fmt=lambda v:f'{v:g} kPa',fontsize=8)
        point=p.context.frame.local_to_display(self.snapshot.source_x_m,self.snapshot.source_y_m)
        ax.scatter(*point,marker='*',s=110,color='#25ccec',edgecolor='black',zorder=5)
        ax.annotate('等效爆炸中心',point,xytext=(8,8),textcoords='offset points',fontproperties=p.font,zorder=6)
