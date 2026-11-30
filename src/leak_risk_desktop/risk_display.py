"""Display-only densification for cell-centred personal-risk results.

The saved risk grid and values remain authoritative. The current display fit
may estimate missing/outer-half-cell values inside the evaluation rectangle.
The legacy conservative interpolator is retained for diagnostic comparisons.
Neither implementation writes values back to calculation results.
"""
from dataclasses import dataclass
import math

import numpy as np


MAX_DISPLAY_WIDTH = 720
MAX_DISPLAY_HEIGHT = 480
MAX_DISPLAY_PIXELS = 320_000


@dataclass(frozen=True)
class RiskDisplayField:
    x: np.ndarray
    y: np.ndarray
    values: np.ma.MaskedArray
    method: str
    source_shape: tuple[int, int]
    estimated: np.ndarray | None = None
    original_valid: np.ndarray | None = None
    original_zero: np.ndarray | None = None
    trace: dict | None = None


def continuous_risk_field(x, y, values, bounds, viewport=(0, 0), visible_fraction=(1., 1.)):
    """Display-only, positive convex kernel fit on ONE complete scalar field.

    Physical-distance Gaussian weights with a C2 compact taper (3.5 median
    cell spacings). No log(epsilon), negative weights, or polynomial overshoot.
    A missing owner needs >=3 non-collinear valid neighbours. Actual zero
    owners stay zero. Outer half-cells decay, rather than copying an edge.
    This is a fit, not a claim of higher calculation accuracy or exact samples.
    The earlier conservative interpolator remains for diagnostic comparison.
    """
    x, y, z = np.asarray(x,float), np.asarray(y,float), np.asarray(values,float)
    if (len(x)<2 or len(y)<2 or z.shape!=(len(y),len(x)) or
            not np.isfinite(x).all() or not np.isfinite(y).all() or
            np.any(np.diff(x)<=0) or np.any(np.diff(y)<=0)):
        return None, '至少需要两行两列有序网格；保留原始显示'
    valid=np.isfinite(z)&(z>=0);zero=valid&(z==0)
    if not valid.any():return None, '没有有效风险值，不生成显示估计'
    width,height=display_shape(z.shape,viewport,visible_fraction)
    # Caps also apply when an original grid itself exceeds the display budget.
    width=min(MAX_DISPLAY_WIDTH,width);height=min(MAX_DISPLAY_HEIGHT,height)
    if width*height>MAX_DISPLAY_PIXELS:
        scale=math.sqrt(MAX_DISPLAY_PIXELS/(width*height));width=int(width*scale);height=int(height*scale)
    tx=np.linspace(bounds[0],bounds[1],max(2,width));ty=np.linspace(bounds[2],bounds[3],max(2,height))
    full_x,full_y=np.meshgrid(tx,ty)
    ox=np.searchsorted((x[:-1]+x[1:])/2,tx);oy=np.searchsorted((y[:-1]+y[1:])/2,ty)
    owner_valid=valid[oy[:,None],ox[None,:]];owner_zero=zero[oy[:,None],ox[None,:]]
    active=~owner_zero
    px,py=full_x[active],full_y[active]
    ox=np.broadcast_to(ox,active.shape)[active]
    oy=np.broadcast_to(oy[:,None],active.shape)[active]
    h=min(float(np.median(np.diff(x))),float(np.median(np.diff(y))))
    radius=3.5*h; sigma=.85*h
    sums=np.zeros_like(px);weights=np.zeros_like(px);count=np.zeros_like(px,dtype=int)
    sx=np.zeros_like(px);sy=sx.copy();sxx=sx.copy();syy=sx.copy();sxy=sx.copy()
    # Bounded local stencil, independent of the total number of risk cells.
    # Axis neighbours are selected by physical radius for nonuniform axes.
    rx=min(len(x),int(math.ceil(radius/np.min(np.diff(x))))+1)
    ry=min(len(y),int(math.ceil(radius/np.min(np.diff(y))))+1)
    if (2*rx+1)*(2*ry+1)>625:
        return None,'网格间距差异过大，保留原始显示，未按均匀网格估计'
    for dy in range(-ry,ry+1):
        iy=oy+dy;inside_y=(iy>=0)&(iy<len(y));iy=np.clip(iy,0,len(y)-1)
        for dx in range(-rx,rx+1):
            ix=ox+dx;inside_x=(ix>=0)&(ix<len(x));ix=np.clip(ix,0,len(x)-1)
            vx=(x[ix]-px)/h;vy=(y[iy]-py)/h
            r2=vx*vx+vy*vy;r=np.sqrt(r2)/3.5
            ok=(inside_y&inside_x&valid[iy,ix]&(r<1))
            taper=np.maximum(0,1-r)**4*(4*r+1)
            w=np.where(ok,np.exp(-r2/(2*(sigma/h)**2))*taper,0.)
            v=np.where(valid[iy,ix],z[iy,ix],0.)
            sums+=w*v;weights+=w;count+=ok
            sx+=w*vx;sy+=w*vy;sxx+=w*vx*vx;syy+=w*vy*vy;sxy+=w*vx*vy
    safe=np.where(weights>0,weights,1.)
    covariance=(sxx/safe-(sx/safe)**2)*(syy/safe-(sy/safe)**2)-(sxy/safe-sx*sy/safe**2)**2
    supported=(weights>0)&(owner_valid[active]|((count>=3)&(covariance>1e-8)))
    dense=sums/safe
    # A real zero remains zero, including its cell ownership area.
    outer=(px<x[0])|(px>x[-1])|(py<y[0])|(py>y[-1])
    ex=np.maximum(x[0]-px,0)+np.maximum(px-x[-1],0)
    ey=np.maximum(y[0]-py,0)+np.maximum(py-y[-1],0)
    dense*=np.exp(-(ex*ex+ey*ey)/(2*h*h))
    full_dense=np.zeros(active.shape);full_dense[active]=dense
    full_supported=owner_zero.copy();full_supported[active]=supported
    estimates=np.zeros(active.shape,dtype=bool);estimates[active]=supported&(~owner_valid[active]|outer)
    return RiskDisplayField(tx,ty,np.ma.array(full_dense,mask=~full_supported),
                            'convex_kernel',z.shape,estimates,valid.copy(),zero.copy()),''


def risk_colour_limits(values):
    """Four visible decades; lower values stay data, never a safety boundary."""
    a=np.ma.asarray(values).compressed();p=a[np.isfinite(a)&(a>0)]
    if not len(p):return None
    high=float(p.max());low=max(float(p.min()),high*1e-4)
    return (min(low,high/10),high)


def risk_colour_map():
    """Shared continuous palette for cloud, contours, labels and colourbar.

    The red portion is deliberately concentrated near the high end.  This
    keeps a genuine saturated-risk plateau red without turning the broad
    middle range into one pale-pink patch.
    """
    from matplotlib.colors import LinearSegmentedColormap
    return LinearSegmentedColormap.from_list('risk_yellow_gold_orange_red',(
        (0.00,'#fff36b'),   # bright yellow: low displayed risk
        (0.28,'#ffd21f'),   # gold
        (0.56,'#ff9818'),   # orange
        (0.82,'#ff542f'),   # orange-red
        (1.00,'#ef1717'),   # vivid red: high risk
    ),N=512)


def format_risk_label(value):
    """Compact engineering label used by on-map contour badges."""
    if not math.isfinite(float(value)) or value <= 0:
        raise ValueError('风险等值线标签必须为有限正数。')
    exponent=int(math.floor(math.log10(value)))
    mantissa=value/(10.**exponent)
    # MathText supplies the exponent glyphs consistently even where the
    # installed CJK UI font has no Unicode superscript-minus glyph.
    return rf'${mantissa:.1f}\times10^{{{exponent}}}$ 次/年'


def risk_contour_levels(values, count=5, custom=()):
    limits=risk_colour_limits(values)
    if limits is None:return []
    a=np.ma.asarray(values).compressed();a=a[np.isfinite(a)&(a>=0)]
    lo,hi=float(a.min()),float(a.max())
    candidates=custom or np.geomspace(*limits,int(count)+2)[1:-1]
    return sorted({float(v) for v in candidates if math.isfinite(float(v)) and 0<float(v) and lo<float(v)<hi})


def parse_risk_levels(text):
    import re
    parts=re.split(r'[,，;；\s]+',text.strip())
    if not text.strip():raise ValueError('请输入风险阈值（次/年），用逗号分隔，例如 1e-8, 1e-7, 1e-6。')
    try:values=[float(v) for v in parts if v]
    except ValueError:raise ValueError('风险阈值必须为数字，可使用科学计数法。') from None
    if len(values)>20 or any(not math.isfinite(v) or v<=0 for v in values):
        raise ValueError('请输入最多20个有限正数风险阈值；未知或零值不是等值线阈值。')
    return tuple(sorted(set(values)))


def _dense_axis(source, goal):
    """Include every source centre exactly in an adaptively densified axis."""
    source = np.asarray(source, dtype=float)
    if len(source) < 2:
        return source.copy()
    subdivisions = max(1, int(math.ceil((max(int(goal), len(source)) - 1) /
                                         (len(source) - 1))))
    pieces = [np.linspace(source[i], source[i + 1], subdivisions,
                          endpoint=False) for i in range(len(source) - 1)]
    return np.concatenate((*pieces, source[-1:]))


def display_shape(source_shape, viewport=(0, 0), visible_fraction=(1., 1.)):
    """Choose a bounded display density from source, viewport and current zoom."""
    rows, columns = source_shape
    vw, vh = viewport
    fx = max(.05, min(1., float(visible_fraction[0] or 1.)))
    fy = max(.05, min(1., float(visible_fraction[1] or 1.)))
    # A zoomed view gets more samples per visible source interval, without an
    # unbounded full-field raster.  Two times the viewport density is enough
    # for antialiased lines on high-DPI screens.
    width = min(MAX_DISPLAY_WIDTH, max(columns, int((vw or columns * 8) / fx)))
    height = min(MAX_DISPLAY_HEIGHT, max(rows, int((vh or rows * 8) / fy)))
    pixels = width * height
    if pixels > MAX_DISPLAY_PIXELS:
        factor = math.sqrt(MAX_DISPLAY_PIXELS / pixels)
        width = max(columns, int(width * factor))
        height = max(rows, int(height * factor))
    # Dense axes must include every source centre, so their lengths are
    # integer multiples of source intervals plus one.  Round down to that
    # lattice, then enforce the total cap on the actual returned dimensions.
    x_step=max(1,(width-1)//max(1,columns-1));y_step=max(1,(height-1)//max(1,rows-1))
    width=x_step*(columns-1)+1;height=y_step*(rows-1)+1
    while width*height>MAX_DISPLAY_PIXELS and (x_step>1 or y_step>1):
        if width>=height and x_step>1:x_step-=1
        elif y_step>1:y_step-=1
        else:x_step-=1
        width=x_step*(columns-1)+1;height=y_step*(rows-1)+1
    return width, height


def _pchip_slopes(axis, values):
    """Fritsch-Carlson/PCHIP slopes, vectorised on the final dimension."""
    axis = np.asarray(axis, dtype=float)
    values = np.asarray(values, dtype=float)
    h = np.diff(axis)
    delta = np.diff(values, axis=-1) / h
    slopes = np.zeros_like(values)
    if len(axis) == 2:
        slopes[..., 0] = delta[..., 0]
        slopes[..., 1] = delta[..., 0]
        return slopes

    left, right = delta[..., :-1], delta[..., 1:]
    same = (left != 0) & (right != 0) & (np.signbit(left) == np.signbit(right))
    w1 = 2 * h[1:] + h[:-1]
    w2 = h[1:] + 2 * h[:-1]
    with np.errstate(divide='ignore', invalid='ignore'):
        harmonic = (w1 + w2) / (w1 / left + w2 / right)
    slopes[..., 1:-1] = np.where(same, harmonic, 0.)

    first = ((2 * h[0] + h[1]) * delta[..., 0] - h[0] * delta[..., 1]) / (h[0] + h[1])
    first = np.where(np.signbit(first) != np.signbit(delta[..., 0]), 0., first)
    first = np.where((np.signbit(delta[..., 0]) != np.signbit(delta[..., 1])) &
                     (np.abs(first) > 3 * np.abs(delta[..., 0])),
                     3 * delta[..., 0], first)
    last = ((2 * h[-1] + h[-2]) * delta[..., -1] - h[-1] * delta[..., -2]) / (h[-1] + h[-2])
    last = np.where(np.signbit(last) != np.signbit(delta[..., -1]), 0., last)
    last = np.where((np.signbit(delta[..., -1]) != np.signbit(delta[..., -2])) &
                    (np.abs(last) > 3 * np.abs(delta[..., -1])),
                    3 * delta[..., -1], last)
    slopes[..., 0], slopes[..., -1] = first, last
    return slopes


def _pchip_axis(axis, values, target):
    slopes = _pchip_slopes(axis, values)
    indices = np.clip(np.searchsorted(axis, target, side='right') - 1,
                      0, len(axis) - 2)
    h = axis[indices + 1] - axis[indices]
    t = (target - axis[indices]) / h
    t2, t3 = t * t, t * t * t
    y0, y1 = values[..., indices], values[..., indices + 1]
    m0, m1 = slopes[..., indices], slopes[..., indices + 1]
    return ((2 * t3 - 3 * t2 + 1) * y0 +
            (t3 - 2 * t2 + t) * h * m0 +
            (-2 * t3 + 3 * t2) * y1 +
            (t3 - t2) * h * m1)


def _bilinear(x, y, z, target_x, target_y, valid):
    ix = np.clip(np.searchsorted(x, target_x, side='right') - 1, 0, len(x) - 2)
    iy = np.clip(np.searchsorted(y, target_y, side='right') - 1, 0, len(y) - 2)
    wx = (target_x - x[ix]) / (x[ix + 1] - x[ix])
    wy = (target_y - y[iy]) / (y[iy + 1] - y[iy])
    x0, x1 = ix[None, :], (ix + 1)[None, :]
    y0, y1 = iy[:, None], (iy + 1)[:, None]
    wx, wy = wx[None, :], wy[:, None]
    dense = ((1 - wx) * (1 - wy) * z[y0, x0] +
             wx * (1 - wy) * z[y0, x1] +
             (1 - wx) * wy * z[y1, x0] +
             wx * wy * z[y1, x1])
    supported = (valid[y0, x0] & valid[y0, x1] &
                 valid[y1, x0] & valid[y1, x1])
    # A missing cell-centre value represents that complete risk cell as
    # unknown.  Keep its Voronoi ownership area masked as well as all quads
    # touching it, so interpolation cannot bridge an unknown hole.
    x_mid = (x[:-1] + x[1:]) / 2
    y_mid = (y[:-1] + y[1:]) / 2
    owner_x = np.searchsorted(x_mid, target_x)
    owner_y = np.searchsorted(y_mid, target_y)
    supported &= valid[owner_y[:, None], owner_x[None, :]]
    return np.ma.masked_where(~supported | ~np.isfinite(dense), dense)


def risk_display_field(x_centres, y_centres, values, viewport=(0, 0),
                       visible_fraction=(1., 1.)):
    """Build one scalar field used by both cloud and contours.

    Separable PCHIP is used only for a complete >=3x3 rectilinear field.  Any
    unknown/invalid point or a small source grid takes the conservative
    bilinear path, whose support mask requires four valid neighbours and never
    bridges an unknown source cell.
    """
    x = np.asarray(x_centres, dtype=float)
    y = np.asarray(y_centres, dtype=float)
    z = np.asarray(values, dtype=float)
    if (x.ndim != 1 or y.ndim != 1 or z.shape != (len(y), len(x)) or
            len(x) < 2 or len(y) < 2 or np.any(np.diff(x) <= 0) or
            np.any(np.diff(y) <= 0)):
        return None, '风险值不是可核验的二维规则网格中心数据'
    valid = np.isfinite(z) & (z >= 0)
    width, height = display_shape(z.shape, viewport, visible_fraction)
    target_x, target_y = _dense_axis(x, width), _dense_axis(y, height)
    safe = np.where(valid, z, 0.)
    method = 'bilinear'
    if valid.all() and len(x) >= 3 and len(y) >= 3:
        along_x = _pchip_axis(x, safe, target_x)
        dense = _pchip_axis(y, along_x.T, target_y).T
        source_min, source_max = float(safe.min()), float(safe.max())
        tolerance = max(abs(source_min), abs(source_max), 1.) * 1e-12
        # Do not conceal a nonphysical overshoot by clipping.  Fall back to
        # bilinear display whenever the separable PCHIP check fails.
        if (np.isfinite(dense).all() and dense.min() >= source_min - tolerance and
                dense.max() <= source_max + tolerance):
            values_out = np.ma.masked_array(dense, mask=np.zeros_like(dense, dtype=bool))
            method = 'pchip'
        else:
            values_out = _bilinear(x, y, safe, target_x, target_y, valid)
    else:
        values_out = _bilinear(x, y, safe, target_x, target_y, valid)
    return RiskDisplayField(target_x, target_y, values_out, method, z.shape), ''

