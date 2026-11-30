"""Shared mouse-transparent map overlay; pages own immutable data adapters."""
from PySide6.QtCore import QObject, QEvent, QPoint, QTimer, Qt
from .concentration_hover import ConcentrationPopup


class MapHover(QObject):
    def __init__(self, canvas, popup=None):
        super().__init__(canvas)
        self.canvas = canvas
        self.popup = popup if popup is not None else ConcentrationPopup(canvas)
        self.records=[];self.artists=[];self.axes=None;self.pending=None;self.key=None
        self.binding=lambda:None
        self.pressed=None;self.dragged=False;self.drag_index=None;self.manual={}
        self.allowed=lambda:True
        self.draw_connection=canvas.mpl_connect('draw_event',self.redraw)
        canvas.installEventFilter(self)

    @staticmethod
    def display_text(text):
        return text.replace('（插值）','').replace('峰值超压：','超压：')

    def stop(self):
        self.pending=None;self.popup.hide();self.pressed=None;self.drag_index=None

    def sync(self):
        key=self.binding()
        if key!=self.key:
            self.clear();self.key=key

    def clear(self):
        self.stop()
        for artist in self.artists:
            if artist.axes is not None:artist.remove()
        self.records.clear();self.artists.clear();self.manual.clear()
        self.canvas.draw_idle()

    def retain(self):
        if self.pending is None:return
        axes,x,y,text,point=self.pending
        if axes not in self.canvas.figure.axes:return
        # Deduplicate in display distance, while storing only actual map coordinates.
        pos=axes.transData.transform((x,y))
        if any(sum((a-b)**2 for a,b in zip(pos,axes.transData.transform((r[0],r[1]))))<=36 for r in self.records):return
        lines=[line for line in text.splitlines() if any(u in line for u in (' vol%',' mg/m³',' kg/m³',' kPa'))]
        if not lines:return
        self.records.append((x,y,'\n'.join(lines)));self.attach(axes);self.popup.hide();self.canvas.draw_idle()

    def attach(self,axes):
        from .visual_theme import theme_colors
        from matplotlib.font_manager import FontProperties
        colors=theme_colors();font=FontProperties(family='Microsoft YaHei',size=9)
        renderer=self.canvas.get_renderer()
        boxes=[]
        for i,(x,y,text) in enumerate(self.records):
            if i*2<len(self.artists):
                marker,a=self.artists[i*2:i*2+2]
            else:
                marker,=axes.plot([x],[y],marker='o',markersize=4,linestyle='',
                    zorder=30,picker=False,scalex=False,scaley=False)
                marker.set_in_layout(False)
                a=axes.annotate('× 关闭\n'+text,(x,y),xytext=(16,16),textcoords='offset points',fontproperties=font,
                    bbox=dict(boxstyle='round,pad=.4'),
                    arrowprops=dict(arrowstyle='-',lw=.6),zorder=31,annotation_clip=True,picker=False)
                a.set_in_layout(False);self.artists.extend((marker,a))
            marker.set_color(colors['text']);a.set_color(colors['text'])
            a.get_bbox_patch().set_facecolor(colors['floating']);a.get_bbox_patch().set_edgecolor(colors['border'])
            a.arrow_patch.set_color(colors['text'])
            # Use rendered text rectangles (not character counts or pixel/point guesses).
            # Reposition on zoom/pan so the label remains readable near map edges.
            best=None
            for radius in (20,60,100,140):
                for dx,dy in ((radius,radius),(radius,-radius),(-radius,radius),(-radius,-radius)):
                    a.set_position((dx,dy));a.update_positions(renderer);a.update_bbox_position_size(renderer)
                    box=a.get_bbox_patch().get_window_extent(renderer)
                    inside=(box.x0>=axes.bbox.x0 and box.x1<=axes.bbox.x1 and
                            box.y0>=axes.bbox.y0 and box.y1<=axes.bbox.y1)
                    if inside and best is None:best=(dx,dy)
                    if inside and not any(box.overlaps(b) for b in boxes):best=(dx,dy);break
                else:continue
                break
            if i in self.manual:best=self.manual[i]
            if best is None:
                a.set_position((16,16));a.update_positions(renderer);a.update_bbox_position_size(renderer)
                box=a.get_bbox_patch().get_window_extent(renderer);scale=72/self.canvas.figure.dpi
                dx=max(axes.bbox.x0-box.x0,0)+min(axes.bbox.x1-box.x1,0)
                dy=max(axes.bbox.y0-box.y0,0)+min(axes.bbox.y1-box.y1,0)
                best=(16+dx*scale,16+dy*scale)
            a.set_position(best);a.update_positions(renderer);a.update_bbox_position_size(renderer)
            box=a.get_bbox_patch().get_window_extent(renderer);scale=72/self.canvas.figure.dpi
            dx=max(axes.bbox.x0-box.x0,0)+min(axes.bbox.x1-box.x1,0)
            dy=max(axes.bbox.y0-box.y0,0)+min(axes.bbox.y1-box.y1,0)
            if dx or dy:
                a.set_position((best[0]+dx*scale,best[1]+dy*scale));a.update_positions(renderer);a.update_bbox_position_size(renderer)
            boxes.append(a.get_bbox_patch().get_window_extent(renderer).frozen())

    def redraw(self,event):
        self.sync()
        if not self.canvas.figure.axes:return
        axes=self.canvas.figure.axes[0]
        if axes is not self.axes:
            self.axes=axes;self.artists=[]
            if self.records:self.attach(axes);QTimer.singleShot(0,self.canvas.draw_idle)
        elif self.records:
            before=[(a.get_position(),a.get_color(),a.get_bbox_patch().get_facecolor()) for a in self.artists[1::2]]
            self.attach(axes)
            after=[(a.get_position(),a.get_color(),a.get_bbox_patch().get_facecolor()) for a in self.artists[1::2]]
            if before!=after:QTimer.singleShot(0,self.canvas.draw_idle)

    def remove(self,index):
        for a in self.artists:
            if a.axes is not None:a.remove()
        self.artists=[];self.records.pop(index)
        self.manual={(i if i<index else i-1):v for i,v in self.manual.items() if i!=index}
        self.attach(self.axes);self.canvas.draw_idle()

    def eventFilter(self, watched, event):
        kind=event.type()
        if kind in (QEvent.Type.Leave,QEvent.Type.Hide,QEvent.Type.Wheel):
            self.stop();return False
        toolbar=getattr(self.canvas,'toolbar',None)
        if not self.allowed() or (toolbar and toolbar.mode) or self.canvas.widgetlock.locked():
            self.stop();return False
        if kind==QEvent.Type.MouseButtonPress:
            if event.button()!=Qt.MouseButton.LeftButton:self.stop();return False
            self.sync();self.popup.hide()
            point=event.position().toPoint();ratio=self.canvas.device_pixel_ratio
            px,py=point.x()*ratio,(self.canvas.height()-point.y())*ratio
            for i,a in reversed(list(enumerate(self.artists[1::2]))):
                box=a.get_bbox_patch().get_window_extent(self.canvas.get_renderer())
                if box.contains(px,py):
                    if py>box.y1-18*ratio:self.remove(i);return True
                    self.drag_index=i;self.drag_origin=a.get_position()
                    self.pressed=point;self.dragged=False;return True
            if self.pending is None:return False
            self.pressed=point;self.dragged=False;return True
        if kind==QEvent.Type.MouseMove and self.pressed is not None:
            delta=event.position().toPoint()-self.pressed
            if delta.manhattanLength()>4:self.dragged=True
            if self.drag_index is not None:
                scale=72*self.canvas.device_pixel_ratio/self.canvas.figure.dpi
                i=self.drag_index
                self.manual[i]=(self.drag_origin[0]+delta.x()*scale,self.drag_origin[1]-delta.y()*scale)
                self.attach(self.axes);self.canvas.draw_idle()
            return True
        if kind==QEvent.Type.MouseButtonRelease and self.pressed is not None:
            if event.button()!=Qt.MouseButton.LeftButton:return False
            delta=event.position().toPoint()-self.pressed
            if not self.dragged and delta.manhattanLength()<=4 and self.drag_index is None:self.retain()
            self.pressed=None;self.drag_index=None;return True
        return False

    def update(self, event, axes, text_at, *, active=True):
        self.sync()
        if (not active or axes is None or event.inaxes is not axes or
                event.xdata is None or event.ydata is None):
            self.stop()
            return
        # Legends live inside axes. Exclude their screen rectangle too.
        legend = axes.get_legend()
        if legend is not None and legend.get_visible() and legend.get_window_extent().contains(event.x, event.y):
            self.stop()
            return
        gui = getattr(event, 'guiEvent', None)
        if gui is not None and hasattr(gui, 'position'):
            point = gui.position().toPoint()
        else:
            ratio = self.canvas.device_pixel_ratio
            point = QPoint(round(event.x/ratio), round(self.canvas.height()-event.y/ratio))
        text=self.display_text(text_at(float(event.xdata),float(event.ydata)))
        self.pending=(axes,float(event.xdata),float(event.ydata),text,point)
        pos=axes.transData.transform((event.xdata,event.ydata))
        if any(sum((a-b)**2 for a,b in zip(pos,axes.transData.transform(r[:2])))<=36 for r in self.records):
            self.popup.hide()
        else:self.popup.display(text,point)
