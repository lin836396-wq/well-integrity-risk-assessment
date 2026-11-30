from .map_layout import map_axes, metric, map_colorbar, colorbar_axis
"""Risk-only canvas reusing M1/M6's checked raster frame, not a new CRS."""
from common import feature_flags as features
import math
import numpy as np
from PySide6.QtCore import Signal,QTimer
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLabel,QSizePolicy
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.ticker import FuncFormatter, MaxNLocator
from .visual_theme import plot_font, style_matplotlib_figure
from .m6_spatial import require_same_local_frame
from .map_theme import type_legend, update_type_legend
from common.region_types import region_color, REGION_FILL_OPACITY



class RiskMap(QWidget):
    cell_selected=Signal(str)
    selection_changed=Signal(object)
    range_selected=Signal(object)
    population_selected=Signal(str)
    cell_edit_requested=Signal(str,object)
    def __init__(self, show_tool_row=True):
        super().__init__();self.context=None;self.grid=None;self.raster=None;self.values=None
        self.targets=();self.show_grid=True;self.selected=None;self.pan=None
        self.show_basemap=True;self.hover_rows={};self.hover_height=None
        self.selection=set();self.mode='single';self.drag=None;self.pending_bounds=None
        self.selected_population=None;self.population_counts={};self.show_population_counts=False;self.population_labels=[]
        self.show_cloud=True;self.show_contours=True;self.show_objects=True;self.show_population=True;self.show_targets=True;self.opacity=.68;self.drag_artist=None
        self.smooth_risk=True;self._risk_display_cache={};self.display_method='raw';self._zoom_serial=0
        self._provided_display_field=None;self._provided_display_key=None;self.display_reason=''
        self.contour_count=5;self.custom_contours=();self.show_estimates=False;self.display_field=None;self.drawn_levels=[]
        self.cloud_artist=None;self.contour_set=None;self.display_clip_bounds=None;self.fill_levels=[]
        self.font=plot_font()
        self.fig=Figure(dpi=100);self.canvas=FigureCanvasQTAgg(self.fig)
        self.canvas.setMinimumSize(200,180)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0);box.setSpacing(4);box.addWidget(self.canvas,1)
        self.type_legend=type_legend();box.addWidget(self.type_legend)
        self.fit_button=QPushButton('适应窗口');self.fit_button.clicked.connect(self.fit_map)
        self.operation_hint=QLabel('滚轮缩放 · 中键平移 · 左键选格')
        self.operation_hint.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.operation_hint.setMinimumWidth(0)
        if show_tool_row:
            row=QHBoxLayout();row.setContentsMargins(0,0,0,0);row.setSpacing(8)
            row.addWidget(self.fit_button);row.addWidget(self.operation_hint,1);box.addLayout(row)
        self.canvas.mpl_connect('scroll_event',self.zoom);self.canvas.mpl_connect('button_press_event',self.press)
        self.canvas.mpl_connect('motion_notify_event',self.move);self.canvas.mpl_connect('button_release_event',self.release)
        self.canvas.mpl_connect('resize_event',lambda event:self._layout_map())
        self.draw(False)

    def fit_map(self):
        self._viewport_owner=None
        self.draw(False)

    def _layout_map(self):
        # Fixed-aspect satellite axes plus a colourbar can collapse Matplotlib's
        # constrained layout on short canvases. Reserve readable, DPI-scaled
        # coordinate/colourbar margins instead; never shrink label fonts.
        if getattr(self,"unified_layout",False):
            if hasattr(self,"ax"):metric(self.ax,self.context.frame if self.context else None)
            return
        w,h=self.fig.bbox.width,self.fig.bbox.height
        if not w or not h:return
        scale=self.fig.dpi/100.
        left=68*scale;bottom=49*scale;top=getattr(self,'title_margin_px',12)*scale
        # A dedicated colourbar axis avoids ``fig.colorbar(..., ax=ax)``
        # repeatedly shrinking the equal-aspect satellite map.  The map then
        # uses the same compact bottom tool-row arrangement as 综合态势.
        bar_margin=getattr(self,'colorbar_margin_px',70)
        right=(bar_margin+24 if getattr(self,'_colourbar_ax',None) is not None else 18)*scale
        width=max(40.,w-left-right);height=max(40.,h-bottom-top)
        if hasattr(self,'ax'):
            self.ax.set_position((left/w,bottom/h,width/w,height/h))
            self.ax.set_anchor('C')
            self.ax.apply_aspect()
            self.ax.xaxis.set_major_locator(MaxNLocator(nbins=max(3,min(7,int(w/scale/140)))))
            self.ax.yaxis.set_major_locator(MaxNLocator(nbins=max(3,min(7,int(h/scale/85)))))
        if getattr(self,'_colourbar_ax',None) is not None:
            pos=self.ax.get_position()
            self._colourbar_ax.set_position(((w-bar_margin*scale)/w,pos.y0,13*scale/w,pos.height))

    def set_data(self,context,grid,values=None,targets=()):
        if context and grid:require_same_local_frame(grid.crs_definition,context.crs)
        if context is not self.context:self.raster=context.read_raster() if context and context.map_path else None
        changed=grid!=self.grid or context!=self.context
        values_changed=values is not self.values
        self.context=context;self.grid=grid;self.values=values;self.targets=targets
        if grid is None:
            self._provided_display_field=None;self._provided_display_key=None
        if changed:
            self.selected=None;self.selection=set();self.pending_bounds=None;self.population_counts={}
            self.selected_population=None
            from modules.module5_risk.population_geometry import clear_geometry_cache
            clear_geometry_cache()
        if changed or values_changed:self._risk_display_cache.clear()
        self.draw(not changed)

    def set_display_field(self,field,key=None,reason=''):
        """Provide a precomputed display-only field for the next redraw.

        The field is never copied into ``values`` and therefore cannot become
        an M5 calculation input.  A stable key lets the owning result page
        cache one bounded field across pan/zoom redraws.
        """
        self._provided_display_field=field;self._provided_display_key=key
        self.display_reason=reason

    def draw(self,preserve=True):
        owner=(getattr(self.context,'region_id',None),getattr(self.context,'version',None))
        if getattr(self,'unified_layout',False):
            preserve=getattr(self,'_viewport_owner',None)==owner and self.context is not None
            self._viewport_owner=owner
        limits=(self.ax.get_xlim(),self.ax.get_ylim()) if preserve and hasattr(self,'ax') else None
        # Count labels are a display layer of their own.  Clear their artist
        # registry before rebuilding the axes; population polygons are rebuilt
        # separately below from ``show_population``.
        self._clear_population_labels()
        self.fig.clear();self.drag_artist=None;self.ax=ax=(map_axes(self.fig) if getattr(self,"unified_layout",False) else self.fig.add_subplot());self._colourbar_ax=None
        self.display_field=None;self.drawn_levels=[];self.cloud_artist=None;self.contour_set=None;self.display_clip_bounds=None;self.fill_levels=[]
        c,g=self.context,self.grid
        if c:
            frame=c.frame
            if self.show_basemap and self.raster is not None:ax.imshow(self.raster,origin='upper',extent=frame.raster_extent,interpolation='none')
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v,p:f'{frame.display_to_local(float(v),0.)[0]:g}'))
            ax.yaxis.set_major_formatter(FuncFormatter(lambda v,p:f'{frame.display_to_local(0.,float(v))[1]:g}'))
            ax.set_xlim(0,frame.pixel_width);ax.set_ylim(0,frame.pixel_height)
        transform=c.frame.local_to_display if c else lambda x,y:(x,y)
        if g:
            # Do not crop/shift a field to fit an unrelated map.
            if c:
                transform(g.xmin,g.ymin);transform(g.xmax,g.ymax)
            ny,nx=g.shape
            xs=np.minimum(g.xmax,g.xmin+np.arange(nx+1)*g.dx);ys=np.minimum(g.ymax,g.ymin+np.arange(ny+1)*g.dy)
            xx,yy=np.meshgrid(xs,ys)
            if c:xx,yy=c.frame.local_grid_to_display(xx,yy)
            if self.values is not None:
                z=np.array([self.values.get(pid,np.nan) if self.values.get(pid) is not None else np.nan for pid,*_ in g.cells()]).reshape(ny,nx)
                # Unknown cells remain NaN/masked in the scalar field and in
                # every result/statistic.  Do not add per-cell borders,
                # hatching or a canvas legend here: those square artists were
                # easily mistaken for calculated risk geometry.  M6 reports
                # the same preserved unknown mask and its causes in the right
                # result summary instead.  The risk-grid editor is unaffected
                # because it never supplies result ``values`` to this branch.
                if np.isfinite(z).any():
                    peak=float(np.nanmax(z))
                    if peak>0:
                        from matplotlib.colors import LogNorm
                        positive=np.ma.masked_where(~np.isfinite(z)|(z<=0),z)
                        from .risk_display import risk_colour_limits,risk_contour_levels,risk_colour_map,format_risk_label
                        low,peak=risk_colour_limits(positive)
                        cmap=risk_colour_map();norm=LogNorm(low,peak)
                        self.risk_cmap=cmap;self.risk_norm=norm
                        plot_x,plot_y,plot_values=xx,yy,positive
                        fill_values=positive
                        contour_x=contour_y=contour_values=None
                        self.display_method='raw'
                        if self.smooth_risk and nx>1 and ny>1:
                            centers=np.array([[(a+b)/2,(d+e)/2] for _,a,b,d,e in g.cells()]).reshape(ny,nx,2)
                            x_centres,y_centres=centers[0,:,0],centers[:,0,1]
                            if limits:
                                visible_x=abs(limits[0][1]-limits[0][0]);visible_y=abs(limits[1][1]-limits[1][0])
                                full_x=abs(xx[0,-1]-xx[0,0]);full_y=abs(yy[-1,0]-yy[0,0])
                                visible=(min(1.,visible_x/full_x) if full_x else 1.,min(1.,visible_y/full_y) if full_y else 1.)
                            else:visible=(1.,1.)
                            field=self._provided_display_field
                            cache_key=(id(self.grid),id(self.values),self.canvas.width(),self.canvas.height(),
                                       round(visible[0],2),round(visible[1],2))
                            if field is None:field=self._risk_display_cache.get(cache_key)
                            if field is None:
                                from .risk_display import continuous_risk_field
                                field,reason=continuous_risk_field(x_centres,y_centres,z,
                                    (g.xmin,g.xmax,g.ymin,g.ymax),(self.canvas.width(),self.canvas.height()),visible)
                                self.display_reason=reason
                                if field is not None:
                                    self._risk_display_cache[cache_key]=field
                                    while len(self._risk_display_cache)>6:self._risk_display_cache.pop(next(iter(self._risk_display_cache)))
                            if field is not None:
                                local_x,local_y=np.meshgrid(field.x,field.y)
                                plot_x,plot_y=(c.frame.local_grid_to_display(local_x,local_y) if c else (local_x,local_y))
                                field_values=np.ma.asarray(field.values)
                                field_data=np.ma.filled(field_values,np.nan)
                                field_mask=np.ma.getmaskarray(field_values)|~np.isfinite(field_data)|(field_data<0)
                                # Keep valid zeros and sub-threshold positive
                                # values available to contourf.  The outer
                                # visible boundary is then the interpolated
                                # ``low`` isoline, rather than the stair-step
                                # edge of a pre-masked raster cell.
                                fill_values=np.ma.array(field_data,mask=field_mask)
                                plot_values=np.ma.masked_where(field_mask|(field_data<=0),field_data)
                                contour_x,contour_y,contour_values=plot_x,plot_y,field.values
                                self.display_method=field.method
                                self.display_field=field
                                if self.show_estimates and field.estimated is not None and field.estimated.any():
                                    estimates_artist=ax.contourf(plot_x,plot_y,field.estimated.astype(float),levels=[.5,1.5],
                                                                colors=['#635bff'],alpha=.25,zorder=6)
                        # One exact boundary is shared by cloud, contours,
                        # white path effects and labels.  It is the
                        # intersection of the evaluation rectangle and the
                        # actual raster coverage; no half display pixel is
                        # allowed to leak into the page background.
                        from matplotlib.patches import Rectangle
                        corners=[transform(g.xmin,g.ymin),transform(g.xmax,g.ymin),
                                 transform(g.xmax,g.ymax),transform(g.xmin,g.ymax)]
                        clip_x0=max(0.,min(p[0] for p in corners)) if c else min(p[0] for p in corners)
                        clip_x1=min(float(c.frame.pixel_width),max(p[0] for p in corners)) if c else max(p[0] for p in corners)
                        clip_y0=max(0.,min(p[1] for p in corners)) if c else min(p[1] for p in corners)
                        clip_y1=min(float(c.frame.pixel_height),max(p[1] for p in corners)) if c else max(p[1] for p in corners)
                        display_clip=Rectangle((clip_x0,clip_y0),max(0.,clip_x1-clip_x0),
                                               max(0.,clip_y1-clip_y0),transform=ax.transData)
                        self.display_clip_bounds=(clip_x0,clip_x1,clip_y0,clip_y1)
                        if 'estimates_artist' in locals():
                            estimates_artist.set_clip_path(ax.patch)
                        # Same scale in raw/smooth comparisons; it is a display
                        # floor, not a zero-risk or acceptance criterion.
                        self.colour_limits=(low,peak)
                        plot_values=np.ma.masked_where(plot_values<low,plot_values)
                        if self.show_cloud:
                            # Keep the base map legible, but do not wash the
                            # whole high-value plateau into pale pink.  Alpha
                            # follows the same logarithmic normalisation as the
                            # colour mapping and stays continuous.
                            mapped=np.ma.filled(norm(plot_values),0.)
                            alpha=self.opacity*(.36+.64*np.clip(mapped,0,1))
                            alpha=np.where(np.ma.getmaskarray(plot_values),0.,alpha)
                            if self.display_method!='raw':
                                # Draw the smooth cloud as densely spaced filled
                                # contours from the exact same scalar field used
                                # by the labelled contour lines.  Crucially,
                                # values below ``low`` remain finite here: the
                                # lowest filled boundary is interpolated at the
                                # threshold instead of following a masked-node
                                # staircase.  Unknown source support remains a
                                # real mask and is never converted to zero.
                                physical_width=max(1,int(self.canvas.width()*self.canvas.devicePixelRatioF()))
                                level_count=max(96,min(192,physical_width//5))
                                self.fill_levels=np.geomspace(low,peak,level_count)
                                mid=np.sqrt(self.fill_levels[:-1]*self.fill_levels[1:])
                                colours=[]
                                for value in mid:
                                    rgba=list(cmap(norm(value)))
                                    rgba[3]=self.opacity*(.54+.46*float(norm(value)))
                                    colours.append(tuple(rgba))
                                artist=ax.contourf(plot_x,plot_y,fill_values,levels=self.fill_levels,
                                    colors=colours,antialiased=True,corner_mask=True,zorder=1)
                                # Same-colour zero-width polygon edges prevent
                                # renderer seams between adjacent fill bands
                                # without adding a visible cell/grid outline.
                                artist.set_edgecolor('face');artist.set_linewidth(0.)
                            else:
                                artist=ax.pcolormesh(plot_x,plot_y,plot_values,cmap=cmap,shading='flat',
                                    antialiased=False,alpha=alpha,norm=norm)
                            # The dense field nodes already end exactly on the
                            # evaluation/raster intersection.  Clip to the axes
                            # patch as well, so a zoomed view cannot paint into
                            # the figure margin (a custom full-domain clip path
                            # would replace Matplotlib's viewport clip).
                            artist.set_clip_path(ax.patch)
                            self.cloud_artist=artist
                            self._colourbar_ax=(colorbar_axis(self.fig) if getattr(self,"unified_layout",False) else self.fig.add_axes([.90,.12,.018,.76]))
                            if self.display_method!='raw':
                                from matplotlib.cm import ScalarMappable
                                colour_source=ScalarMappable(norm=norm,cmap=cmap);colour_source.set_array([])
                            else:colour_source=artist
                            cb=self.fig.colorbar(colour_source,cax=self._colourbar_ax)
                            cb.set_label('个人风险（次/年）',fontproperties=self.font)
                        # Threshold selection remains anchored to the saved
                        # official grid, so raw/smooth toggles keep the same
                        # numerical levels.  Their geometry is traced on the
                        # dense display field below.
                        level_values=np.ma.masked_invalid(z)
                        levels=risk_contour_levels(level_values,self.contour_count,self.custom_contours)
                        self.drawn_levels=levels
                        if self.show_contours and nx>1 and ny>1 and levels:
                            if contour_values is None:
                                centers=np.array([[(a+b)/2,(d+e)/2] for _,a,b,d,e in g.cells()]).reshape(ny,nx,2)
                                cx,cy=centers[:,:,0],centers[:,:,1]
                                if c:cx,cy=c.frame.local_grid_to_display(cx,cy)
                                contour_x,contour_y,contour_values=cx,cy,np.ma.masked_invalid(z)
                            import matplotlib.patheffects as pe
                            line_colours=[cmap(norm(level)) for level in levels]
                            cs=ax.contour(contour_x,contour_y,contour_values,levels=levels,
                                          colors=line_colours,linewidths=1.35,alpha=.98,
                                          antialiased=True,corner_mask=False,zorder=4)
                            cs.set_clip_path(ax.patch)
                            self.contour_set=cs
                            cs.set_path_effects([pe.Stroke(linewidth=3.0,foreground='white',alpha=.64),pe.Normal()])
                            label_positions=[]
                            reserved_positions=[]
                            # Keep contour badges away from the stable anchors
                            # of population/target names.  The later annotation
                            # artists are rebuilt independently, so this is a
                            # placement hint only and never changes data/layers.
                            if c and self.show_objects:
                                if self.show_population:
                                    from modules.module5_risk.object_population import snapshot_objects
                                    from modules.module5_risk.population_geometry import geometry
                                    for population in snapshot_objects(c):
                                        try:point=geometry(population).representative_point();px,py=transform(point.x,point.y)
                                        except ValueError:px,py=transform(population.x,population.y)
                                        reserved_positions.append(ax.transData.transform((px,py)))
                                if self.show_targets:
                                    for target in c.targets:
                                        if target.geometry.shape=='point':
                                            point=target.geometry.points[0];reserved_positions.append(ax.transData.transform(transform(point.x_m,point.y_m)))
                            def add_contour_badge(pos,centre,level,colour):
                                rgb=colour[:3];luminance=.2126*rgb[0]+.7152*rgb[1]+.0722*rgb[2]
                                horizontal=1 if pos[0]<(clip_x0+clip_x1)/2 else -1
                                vertical=1 if pos[1]<(clip_y0+clip_y1)/2 else -1
                                text=ax.annotate(format_risk_label(level),xy=pos,xytext=(7*horizontal,7*vertical),textcoords='offset points',
                                    fontproperties=self.font,fontsize=8.5,fontweight='bold',
                                    color='#111827' if luminance>.58 else 'white',
                                    ha='left' if horizontal>0 else 'right',va='bottom' if vertical>0 else 'top',
                                    bbox=dict(boxstyle='round,pad=.23',facecolor=colour,edgecolor='white',linewidth=.8,alpha=.96),
                                    arrowprops=dict(arrowstyle='-',color=colour,linewidth=1.0,shrinkA=0,shrinkB=2),
                                    annotation_clip=True,clip_on=True,zorder=8)
                                text.set_clip_path(ax.patch);text.set_in_layout(False);label_positions.append(ax.transData.transform(pos))
                            # Label each threshold's dominant connected curve
                            # once.  A second component is labelled only when it
                            # is a genuinely large independent region.
                            for level_index,(level,segments,colour) in enumerate(zip(cs.levels,cs.allsegs,line_colours)):
                                candidates=sorted((s for s in segments if len(s)>12),key=len,reverse=True)
                                if not candidates:continue
                                candidates=candidates[:2] if len(candidates)>1 and len(candidates[1])>=.58*len(candidates[0]) else candidates[:1]
                                for component_index,segment in enumerate(candidates):
                                    placed=False
                                    centre=np.mean(segment,axis=0)
                                    # Golden-angle staggering keeps labels for
                                    # concentric levels on different sides of
                                    # the cloud instead of stacking them.  A
                                    # path's first vertex is arbitrary, so use
                                    # its geometric angle, not a vertex index.
                                    base=(.08+level_index*.61803398875+component_index*.31)%1.
                                    fallback=None;fallback_score=-1.
                                    for offset in (0,.125,-.125,.25,-.25,.375,-.375,.5):
                                        angle=2*math.pi*((base+offset)%1.)
                                        vector=segment-centre
                                        length=np.linalg.norm(vector,axis=1)
                                        unit=np.divide(vector,length[:,None],out=np.zeros_like(vector),where=length[:,None]>0)
                                        pos=segment[int(np.argmax(unit@np.array([math.cos(angle),math.sin(angle)])))]
                                        pixel=ax.transData.transform(pos)
                                        distances=[np.linalg.norm(pixel-p) for p in (*label_positions,*reserved_positions)]
                                        score=min(distances) if distances else float('inf')
                                        if score>fallback_score:fallback,fallback_score=pos,score
                                        if any(np.linalg.norm(pixel-p)<58 for p in label_positions):continue
                                        if any(np.linalg.norm(pixel-p)<95 for p in reserved_positions):continue
                                        add_contour_badge(pos,centre,level,colour);placed=True;break
                                    # The requirement is one visible label per
                                    # principal threshold.  Golden staggering
                                    # makes this fallback rare, but a compact
                                    # cloud must not silently lose levels just
                                    # because all candidate pixels are close.
                                    if not placed:add_contour_badge(fallback,centre,level,colour)
                        self.canvas.setToolTip(f'色标下限 {low:.3g} 次/年，仅为显示阈值，不是安全界限；更低正值保留于原始数据。\n紫色：显示估计区域（开启后显示）。原始未知值不参与计算统计。')
                    else:
                        # A constant zero field has no nonzero colour range.
                        # Do not allow Colorbar's nonsingular expansion to invent negatives.
                        ax.text(.01,.99,'有效单元 IR = 0 次/年；其余位置未知',va='top',transform=ax.transAxes,fontproperties=self.font,
                                color='#111827',bbox=dict(facecolor='white',edgecolor='none',alpha=.8))
            if self.show_grid:
                from matplotlib.collections import LineCollection
                # Decimate only the grid-line overlay, never cells/selection/data.
                step=max(1,math.ceil(max(nx,ny)/250))
                lines=[np.column_stack((xx[:,i],yy[:,i])) for i in sorted(set(range(0,nx+1,step))|{nx})]+[np.column_stack((xx[j,:],yy[j,:])) for j in sorted(set(range(0,ny+1,step))|{ny})]
                ax.add_collection(LineCollection(lines,colors='#2dd4bf',linewidths=.45,alpha=.7))
            from matplotlib.collections import PolyCollection
            polygons=[]
            # A sparse selection must not materialise every cell on each redraw.
            for pid in sorted(self.selection):
                try:
                    prefix,j,i=pid.split(':');j,i=int(j),int(i)
                    if prefix!='cell' or not (0<=i<nx and 0<=j<ny):continue
                except (ValueError,AttributeError):continue
                x0=g.xmin+i*g.dx;x1=min(g.xmax,x0+g.dx)
                y0=g.ymin+j*g.dy;y1=min(g.ymax,y0+g.dy)
                polygons.append([transform(x0,y0),transform(x1,y0),transform(x1,y1),transform(x0,y1)])
            if polygons:ax.add_collection(PolyCollection(polygons,facecolors='#f59e0b55',edgecolors='#d97706',linewidths=1))
            self.boundary((g.xmin,g.xmax,g.ymin,g.ymax),transform,'#0f766e','-')
            if not c:ax.set_xlim(g.xmin,g.xmax);ax.set_ylim(g.ymin,g.ymax)
        if self.pending_bounds:self.boundary(self.pending_bounds,transform,'#c026d3','--')
        context_target_ids={t.target_id for t in c.targets} if c else set()
        extra_targets=tuple(t for t in self.targets if t.target_id not in context_target_ids)
        for t in extra_targets if self.show_objects and self.show_targets else ():
            try:x,y=transform(t.x_m,t.y_m)
            except ValueError:continue
            ax.plot(x,y,'D',color=region_color(t),markeredgecolor='white',markersize=6,zorder=8)
            ax.annotate(t.name,(x,y),xytext=(4,4),textcoords='offset points',fontproperties=self.font)
        if c and self.show_objects:
            from modules.module5_risk.object_population import snapshot_objects
            population_records={record.population_id:record for record in c.populations}
            for p in snapshot_objects(c) if self.show_population else ():
                color=region_color(population_records[p.object_id])
                from modules.module5_risk.population_geometry import geometry
                from shapely.geometry.polygon import orient
                from matplotlib.path import Path
                from matplotlib.patches import PathPatch
                try:
                    original=population_records[p.object_id].geometry
                    if original.shape=='circle':
                        # Display the saved circle; never infer allocation
                        # geometry or feed this display approximation to M5.
                        from shapely.geometry import Point, MultiPolygon
                        geom=MultiPolygon([Point(p.x,p.y).buffer(original.radius_m,quad_segs=32)])
                    else:geom=geometry(p)
                    for polygon in geom.geoms:
                        polygon=orient(polygon,sign=1.)
                        vertices=[];codes=[]
                        for ring in (polygon.exterior,*polygon.interiors):
                            coords=[transform(*v) for v in ring.coords]
                            vertices.extend(coords);codes.extend([Path.MOVETO]+[Path.LINETO]*(len(coords)-2)+[Path.CLOSEPOLY])
                        from matplotlib.colors import to_rgba
                        patch=PathPatch(Path(vertices,codes),facecolor=to_rgba(color,REGION_FILL_OPACITY),edgecolor=color,
                                        linewidth=3.2 if p.object_id==self.selected_population else 1.6,zorder=3)
                        patch.set_gid('population:'+p.object_id)
                        ax.add_patch(patch)
                    point=geom.representative_point();x,y=transform(point.x,point.y)
                    name=p.name
                except ValueError:
                    # Show the recorded boundary verbatim, but never fill an
                    # invalid polygon or infer an area from its bounding box.
                    for part in p.polygons:
                        for ring in (part.exterior,*part.holes):
                            coords=[transform(*v) for v in (*ring,ring[0])] if ring else []
                            if coords:ax.plot(*zip(*coords),color='#dc2626',linestyle='--',linewidth=1.6,zorder=4)
                    x,y=transform(p.x,p.y);name=f'{p.name}（边界待核对）'
                ax.plot(x,y,'s',color=color,markersize=4)
                ax.annotate(name,(x,y),xytext=(4,-13),textcoords='offset points',fontproperties=self.font,
                            color=color,bbox=dict(facecolor='white',alpha=.85,edgecolor='none'),zorder=6)
            for t in c.targets if self.show_targets else ():
                from matplotlib.patches import Polygon
                from matplotlib.colors import to_rgba
                color=region_color(t);shape=t.geometry;coords=[transform(p.x_m,p.y_m) for p in shape.points]
                x,y=coords[0]
                if shape.shape=='circle':
                    p=shape.points[0]
                    coords=[transform(p.x_m+shape.radius_m*math.cos(a),p.y_m+shape.radius_m*math.sin(a)) for a in np.linspace(0,2*math.pi,65)]
                if len(coords)>1:
                    patch=Polygon(coords,facecolor=to_rgba(color,REGION_FILL_OPACITY),edgecolor=color,linestyle='--',linewidth=2,zorder=3.5)
                    patch.set_gid('target:'+t.target_id);ax.add_patch(patch)
                ax.plot(x,y,'D',color=color,markeredgecolor='white',markersize=7,zorder=8)
                ax.annotate(t.name,(x,y),xytext=(5,7),textcoords='offset points',fontproperties=self.font,
                            color=color,bbox=dict(facecolor='white',alpha=.85,edgecolor='none'),zorder=8)
        update_type_legend(self.type_legend,
                           c.populations if c and self.show_objects and self.show_population else (),
                           (*c.targets,*extra_targets) if c and self.show_objects and self.show_targets else
                           extra_targets if self.show_objects and self.show_targets else ())
        if self.values is not None and getattr(self,'result_title',''):ax.set_title(self.result_title,fontproperties=self.font)
        ax.set_aspect('equal');ax.set_xlabel('X（m，向东）',fontproperties=self.font);ax.set_ylabel('Y（m，向北）',fontproperties=self.font)
        if not c and not g:ax.text(.5,.5,'选择区域并生成独立风险网格',ha='center',transform=ax.transAxes,fontproperties=self.font)
        if self.values is not None and self.smooth_risk:
            ax.text(.01,.01,'显示场仅用于图件；计算基于原始风险网格',transform=ax.transAxes,fontproperties=self.font,fontsize=8,
                    color='#1f2937',bbox=dict(facecolor='white',alpha=.9,edgecolor='none'),zorder=9)
        if limits:ax.set_xlim(limits[0]);ax.set_ylim(limits[1])
        self.update_population_labels()
        # Map annotations are overlays, not layout constraints. At a narrow
        # viewport long notes/contour labels must not collapse the axes or push
        # the actual coordinate labels outside the canvas.
        for text in ax.texts:text.set_in_layout(False)
        self._layout_map()
        style_matplotlib_figure(self.fig);self.canvas.draw_idle()

    def update_population_labels(self):
        self._clear_population_labels()
        if not self.show_population_counts or not self.grid:return
        transform=self.context.frame.local_to_display if self.context else lambda x,y:(x,y)
        ax=self.ax;xl=ax.get_xlim();yl=ax.get_ylim();g=self.grid
        a=ax.transData.transform(transform(g.xmin,g.ymin));b=ax.transData.transform(transform(g.xmin+g.dx,g.ymin+g.dy))
        if abs(b[0]-a[0])/self.canvas.devicePixelRatioF()<65 or abs(b[1]-a[1])/self.canvas.devicePixelRatioF()<32:return
        for pid,x0,x1,y0,y1 in g.cells():
            value=self.population_counts.get(pid)
            if value is None:continue
            x,y=transform((x0+x1)/2,(y0+y1)/2)
            if not min(xl)<=x<=max(xl) or not min(yl)<=y<=max(yl):continue
            self.population_labels.append(ax.text(x,y,f'{value:.2f}',ha='center',va='center',fontproperties=self.font,fontsize=9,color='#1f2937',bbox=dict(facecolor='white',alpha=.8,edgecolor='none',pad=1),zorder=7))
            if len(self.population_labels)>=200:break

    def _clear_population_labels(self):
        """Remove only the grid-population label layer, if it still exists."""
        for label in self.population_labels:
            try:
                if label.axes is not None:label.remove()
            except (NotImplementedError,ValueError):
                # A full axes rebuild may already have detached the artist.
                pass
        self.population_labels=[]

    def set_population_region_visible(self,visible):
        self.show_population=bool(visible)
        self.draw(True)

    def set_population_count_labels_visible(self,visible):
        self.show_population_counts=bool(visible)
        # Toggling numbers must not recreate or alter the region layer.
        self.update_population_labels();self.canvas.draw_idle()

    def zoom(self,e):
        if e.inaxes!=self.ax or e.xdata is None:return
        factor=.8 if e.button=='up' else 1.25
        self.ax.set_xlim([e.xdata+(v-e.xdata)*factor for v in self.ax.get_xlim()]);self.ax.set_ylim([e.ydata+(v-e.ydata)*factor for v in self.ax.get_ylim()]);self.update_population_labels();self.canvas.draw_idle()
        # Keep wheel interaction immediate; rebuild the bounded display grid
        # once after the user pauses, using the new visible fraction.
        self._zoom_serial+=1;serial=self._zoom_serial
        QTimer.singleShot(140,lambda:self._refresh_zoom(serial))
    def _refresh_zoom(self,serial):
        if serial==self._zoom_serial and self.isVisible():self.draw(True)
    def press(self,e):
        if self.mode in ('range','box') and (e.xdata is None or e.ydata is None):
            display_x,display_y=self.ax.transData.inverted().transform((e.x,e.y))
            x,y=self.context.frame.display_to_local(float(display_x),float(display_y)) if self.context else (display_x,display_y)
            from matplotlib.patches import Rectangle
            self.drag=(x,y);self.drag_artist=Rectangle((display_x,display_y),0,0,fill=False,edgecolor='#c026d3',linestyle='--',linewidth=1.5)
            self.ax.add_patch(self.drag_artist);return
        if e.inaxes!=self.ax or e.xdata is None:return
        if e.button==2:self.pan=(e.x,e.y,self.ax.get_xlim(),self.ax.get_ylim());return
        if e.button!=1:return
        x,y=self.context.frame.display_to_local(float(e.xdata),float(e.ydata)) if self.context else (e.xdata,e.ydata)
        if self.mode=='population' and self.context:
            from modules.module5_risk.object_population import snapshot_objects
            from modules.module5_risk.population_geometry import geometry
            from shapely.geometry import Point
            hits=[]
            for p in snapshot_objects(self.context) if self.show_population else ():
                try:
                    if geometry(p).covers(Point(x,y)):hits.append(p)
                except ValueError:continue
            if len(hits)>1:
                from PySide6.QtWidgets import QMenu
                from PySide6.QtGui import QCursor
                menu=QMenu(self);actions={menu.addAction(f'{p.name} · {p.total:g}人'):p.object_id for p in hits}
                choice=menu.exec(QCursor.pos());oid=actions.get(choice)
            else:oid=hits[0].object_id if hits else None
            if oid:self.selected_population=oid;self.population_selected.emit(oid);self.draw()
            return
        if self.mode in ('range','box'):
            from matplotlib.patches import Rectangle
            self.drag=(x,y);self.drag_artist=Rectangle((e.xdata,e.ydata),0,0,fill=False,edgecolor='#c026d3',linestyle='--',linewidth=1.5);self.ax.add_patch(self.drag_artist);return
        if not self.grid:return
        g=self.grid
        if not(g.xmin<=x<g.xmax and g.ymin<=y<g.ymax):return
        self.selected=f'cell:{math.floor((y-g.ymin)/g.dy)}:{math.floor((x-g.xmin)/g.dx)}'
        if self.mode=='multi' or e.key in ('control','ctrl'):
            self.selection.symmetric_difference_update({self.selected})
        else:self.selection={self.selected}
        self.draw();self.cell_selected.emit(self.selected);self.selection_changed.emit(set(self.selection))
        if getattr(e,'dblclick',False):self.cell_edit_requested.emit(self.selected,(e.x/self.canvas.devicePixelRatioF(),self.canvas.height()-e.y/self.canvas.devicePixelRatioF()))

    def boundary(self,bounds,transform,color,style):
        x0,x1,y0,y1=bounds
        p=[transform(x0,y0),transform(x1,y0),transform(x1,y1),transform(x0,y1),transform(x0,y0)]
        self.ax.plot(*zip(*p),color=color,linestyle=style,linewidth=1.5)

    def release(self,e):
        self.pan=None
        if not self.drag:return
        start=self.drag;self.drag=None
        # A box drag may legitimately finish just outside the axes after a
        # zoom/pan. Convert that final canvas position instead of discarding
        # the user's selection.
        if e.xdata is None or e.ydata is None:
            display_x,display_y=self.ax.transData.inverted().transform((e.x,e.y))
        else:display_x,display_y=e.xdata,e.ydata
        x,y=self.context.frame.display_to_local(float(display_x),float(display_y)) if self.context else (display_x,display_y)
        bounds=(min(x,start[0]),max(x,start[0]),min(y,start[1]),max(y,start[1]))
        if bounds[0]==bounds[1] or bounds[2]==bounds[3]:self.draw();return
        if self.mode=='range':self.pending_bounds=bounds;self.range_selected.emit(bounds)
        elif self.grid:
            self.selection={pid for pid,a,b,c,d in self.grid.cells() if bounds[0]<=(a+b)/2<=bounds[1] and bounds[2]<=(c+d)/2<=bounds[3]}
            self.selected=None;self.selection_changed.emit(set(self.selection))
        self.draw()

    def clear_selection(self):
        self.selection=set();self.selected=None;self.draw();self.selection_changed.emit(set())
    def move(self,e):
        if not self.pan and not self.drag:
            if features.MAP_HOVER:self.canvas.setToolTip(self.hover_text(e.xdata,e.ydata) if e.inaxes==self.ax and e.xdata is not None and e.ydata is not None else '')
        if self.drag and self.drag_artist and e.inaxes==self.ax and e.xdata is not None:
            transform=self.context.frame.local_to_display if self.context else lambda x,y:(x,y)
            a,b=transform(*self.drag);self.drag_artist.set_bounds(min(a,e.xdata),min(b,e.ydata),abs(e.xdata-a),abs(e.ydata-b));self.canvas.draw_idle()
        if not self.pan:return
        x,y,xlim,ylim=self.pan;b=self.ax.bbox
        dx=(e.x-x)/b.width*(xlim[1]-xlim[0]);dy=(e.y-y)/b.height*(ylim[1]-ylim[0])
        self.ax.set_xlim(xlim[0]-dx,xlim[1]-dx);self.ax.set_ylim(ylim[0]-dy,ylim[1]-dy);self.update_population_labels();self.canvas.draw_idle()
    def hover_text(self,x,y):
        """O(1) original-cell lookup, never interpolates or redraws the canvas.

        A containing cell represents its centre value (nearest regular grid
        sample); right/top outer boundaries belong to the last cell. Unknown
        values and points outside the calculation domain are never zero-filled.
        """
        if not features.MAP_HOVER:return ''
        if self.context:x,y=self.context.frame.display_to_local(x,y)
        text=[f'X={x:.3f} m；Y={y:.3f} m']
        from .plot_hover import recorded_geographic_hint
        geographic=recorded_geographic_hint(self.context,x,y)
        if geographic:text.append(geographic)
        g=self.grid
        if not g or not(g.xmin<=x<=g.xmax and g.ymin<=y<=g.ymax):return '\n'.join(text+['无有效结果（超出计算域）'])
        nx,ny=math.ceil((g.xmax-g.xmin)/g.dx),math.ceil((g.ymax-g.ymin)/g.dy)
        i=min(nx-1,int((x-g.xmin)/g.dx));j=min(ny-1,int((y-g.ymin)/g.dy));pid=f'cell:{j}:{i}'
        text.append('网格：'+pid+'（原始网格中心值）')
        if self.hover_height is not None:text.append(f'计算高度：{self.hover_height:g} m')
        if self.show_cloud or self.show_contours:
            value=(self.values or {}).get(pid)
            text.append(f'个人风险：{value:.8g} 次/年' if value is not None and math.isfinite(value) else '无有效结果')
            text.extend(self.hover_rows.get(pid,()))
        return '\n'.join(text)
    def on_visual_theme_changed(self,theme):style_matplotlib_figure(self.fig,theme);self.canvas.draw_idle()
