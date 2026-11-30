"""Stable map viewport. Only display limits expand; native grids never change."""
from matplotlib.axes import Axes

MAP_RECT=(.09,.13,.68,.77)

class WideMapAxes(Axes):
    metric_aspect=1.
    def apply_aspect(self,position=None):
        self._set_position(getattr(self,'_export_layout_rect',MAP_RECT),which='active')
        # Export retains the live limits. Its reserved rectangle preserves the
        # physical map aspect even when a legend adds space outside the axes.
        if hasattr(self,'_export_layout_rect'):return
        limits=(*self.get_xlim(),*self.get_ylim())
        if limits != getattr(self,'_fitted_limits',None):self._requested_limits=limits
        x0,x1,y0,y1=self._requested_limits
        self.set_xlim(x0,x1,emit=False);self.set_ylim(y0,y1,emit=False)
        box=self._position.transformed(self.figure.transFigure)
        if box.width<=0 or box.height<=0:return
        ratio=box.width/box.height*self.metric_aspect
        dx=x1-x0;dy=y1-y0
        if dx<=0 or dy<=0:return
        if dx/dy<ratio:
            mid=(x0+x1)/2;self.set_xlim(mid-dy*ratio/2,mid+dy*ratio/2,emit=False)
        elif dx/dy>ratio:
            mid=(y0+y1)/2;self.set_ylim(mid-dx/ratio/2,mid+dx/ratio/2,emit=False)
        self._fitted_limits=(*self.get_xlim(),*self.get_ylim())

def map_axes(fig):
    fig.set_layout_engine(None)
    fig._map_bar_count=0
    return fig.add_axes(MAP_RECT,axes_class=WideMapAxes)

def metric(ax,frame=None):
    ax.metric_aspect=1. if frame is None else ((frame.ymax-frame.ymin)/frame.pixel_height)/((frame.xmax-frame.xmin)/frame.pixel_width)
    ax.apply_aspect()

def colorbar_axis(fig):
    i=getattr(fig,'_map_bar_count',0);fig._map_bar_count=i+1
    return fig.add_axes((.80+i*.065,.13,.013,.77))

def map_colorbar(fig,artist,**kwargs):
    return fig.colorbar(artist,cax=colorbar_axis(fig))



def sidebar(widget):
    widget.setMinimumWidth(250);widget.setMaximumWidth(310)
