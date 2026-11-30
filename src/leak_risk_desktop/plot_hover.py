"""Read-only nearest-node sampling on ascending Cartesian saved grids.

No interpolation, extrapolation, zero filling or redraw. Axis binary searches
are O(log n), independent of the number of cells in the image.
"""
import numpy as np

def recorded_geographic_hint(context,x,y):
    """Show only an existing nearby M1 well's coordinates, explicitly labelled.

    A single map calibration point does not define a geographic projection;
    cursor longitude/latitude is never extrapolated from that anchor.
    """
    if context is None:return ''
    tolerance=.006*min(context.frame.xmax-context.frame.xmin,context.frame.ymax-context.frame.ymin)
    points=[p for p in context.wells if p.longitude_deg is not None and p.latitude_deg is not None and (p.x_m-x)**2+(p.y_m-y)**2<=tolerance**2]
    if not points:return ''
    p=min(points,key=lambda p:(p.x_m-x)**2+(p.y_m-y)**2)
    return f'记录井站 {p.well_name}：经度{p.longitude_deg:.7f}°，纬度{p.latitude_deg:.7f}°（M1记录点，非鼠标坐标换算）'

def nearest_grid(x_axis,y_axis,values,x,y):
    xa=np.asarray(x_axis);ya=np.asarray(y_axis)
    if xa.ndim==2:xa=xa[0,:]
    if ya.ndim==2:ya=ya[:,0]
    if not len(xa) or not len(ya) or not(xa[0]<=x<=xa[-1] and ya[0]<=y<=ya[-1]):return None
    def index(axis,value):
        right=min(len(axis)-1,int(np.searchsorted(axis,value)))
        return right-1 if right>0 and abs(value-axis[right-1])<=abs(value-axis[right]) else right
    j,i=index(xa,x),index(ya,y);value=values[i,j]
    return i,j,float(value) if np.isfinite(value) else None
