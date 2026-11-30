from .map_layout import map_axes, metric, map_colorbar, colorbar_axis
"""Render verified M1 geometry and already-saved M3 result layers."""
from common import feature_flags as features

from collections import OrderedDict
from dataclasses import dataclass

import numpy as np
from .map_theme import update_type_legend
from common.region_types import region_color, REGION_FILL_OPACITY

PALETTES = (
    ('multicolor', '多色渐变'),
    ('purple', '紫红渐变'),
    ('orange', '橙黄渐变'),
)

MAX_SMOOTH_WIDTH = 720
MAX_SMOOTH_HEIGHT = 480
MAX_SMOOTH_PIXELS = 320_000
MAX_CONTOUR_WIDTH = 160
MAX_CONTOUR_HEIGHT = 100


def fixed_contour_specs(fixed_levels=()):
    """Normalize optional engineering thresholds to ``(value, label)`` pairs."""
    if isinstance(fixed_levels, dict):
        fixed_levels = tuple(fixed_levels.items())
    specs = []
    for item in fixed_levels or ():
        name = ''
        value = item
        if isinstance(item, dict):
            value = item.get('value', item.get('level'))
            name = str(item.get('name', item.get('label', '')) or '')
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            if isinstance(item[0], str):
                name, value = item[0], item[1]
            elif isinstance(item[1], str):
                value, name = item[0], item[1]
            else:
                value = item[0]
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if np.isfinite(value):
            specs.append((value, str(name).strip()))
    return tuple(specs)


def display_contour_levels(values, auxiliary_count=5, fixed_levels=()):
    """Build display levels while preserving supplied engineering thresholds."""
    data = np.asarray(values, dtype=float)
    positive = data[np.isfinite(data) & (data > 0)]
    count = max(3, min(12, int(auxiliary_count)))
    if positive.size == 0:
        return np.asarray([], dtype=float)
    low, high = float(np.min(positive)), float(np.max(positive))
    if not high > low:
        return np.asarray([], dtype=float)
    auxiliary = np.linspace(low, high, count + 2, dtype=float)[1:-1]
    fixed = [level for level, _ in fixed_contour_specs(fixed_levels) if low <= level <= high]
    return np.asarray(sorted(set((*auxiliary.tolist(), *fixed))), dtype=float)


def _contour_label(value, unit='', scientific=False, name=''):
    value = float(value)
    number = f'{value:.2e}' if scientific else f'{value:.3g}'
    return ' '.join(part for part in (name, number, unit) if part)


def _representative_contour_position(segment, ordinal, occupied, transform):
    """Choose a well-separated point on the longest representative segment."""
    distances = np.hypot(np.diff(segment[:, 0]), np.diff(segment[:, 1]))
    cumulative = np.concatenate(([0.], np.cumsum(distances)))
    if cumulative[-1] <= 0:
        return None
    fractions = np.linspace(.10, .90, 9)
    candidates = []
    for fraction in np.roll(fractions, ordinal % len(fractions)):
        target = cumulative[-1] * fraction
        index = min(int(np.searchsorted(cumulative, target)), len(segment) - 1)
        point = np.asarray(segment[index], dtype=float)
        display_point = np.asarray(transform.transform(point), dtype=float)
        separation = min((float(np.linalg.norm(display_point - used)) for used in occupied), default=1e9)
        candidates.append((separation, point, display_point))
    _, point, display_point = max(candidates, key=lambda row: row[0])
    occupied.append(display_point)
    return tuple(point)


def _contour_samples(smoothed):
    """Take a bounded sample of the shared display field for responsive contours."""
    rows, columns = smoothed.values.shape
    column_index = np.unique(np.linspace(0, columns - 1, min(columns, MAX_CONTOUR_WIDTH), dtype=int))
    row_index = np.unique(np.linspace(0, rows - 1, min(rows, MAX_CONTOUR_HEIGHT), dtype=int))
    x = np.linspace(smoothed.extent[0], smoothed.extent[1], columns)[column_index]
    y = np.linspace(smoothed.extent[2], smoothed.extent[3], rows)[row_index]
    x_grid, y_grid = np.meshgrid(x, y)
    return x_grid, y_grid, smoothed.values[np.ix_(row_index, column_index)]


@dataclass(frozen=True)
class SmoothScalarField:
    """Display-only bilinear samples inside one verified rectilinear grid."""

    values: np.ma.MaskedArray
    extent: tuple[float, float, float, float]
    source_shape: tuple[int, int]


def _rectilinear_axes(x_grid, y_grid, values):
    """Normalize regular/non-uniform rectangular coordinates to ascending axes."""
    x = np.asarray(x_grid, dtype=float)
    y = np.asarray(y_grid, dtype=float)
    z = np.asarray(values, dtype=float)
    if x.ndim != 2 or x.shape != y.shape or x.shape != z.shape or min(x.shape) < 2:
        return None, '浓度矩阵与坐标网格形状不一致'
    scale = max(float(np.max(np.abs(x))), float(np.max(np.abs(y))), 1.0)
    atol = scale * 1e-10
    if (np.allclose(x, np.broadcast_to(x[0, :], x.shape), rtol=0., atol=atol) and
            np.allclose(y, np.broadcast_to(y[:, 0, None], y.shape), rtol=0., atol=atol)):
        xa, ya, za = x[0, :].copy(), y[:, 0].copy(), z.copy()
    elif (np.allclose(x, np.broadcast_to(x[:, 0, None], x.shape), rtol=0., atol=atol) and
          np.allclose(y, np.broadcast_to(y[0, :], y.shape), rtol=0., atol=atol)):
        xa, ya, za = x[:, 0].copy(), y[0, :].copy(), z.T.copy()
    else:
        return None, '当前结果不是可核验的矩形网格'
    if xa[0] > xa[-1]:
        xa = xa[::-1]; za = za[:, ::-1]
    if ya[0] > ya[-1]:
        ya = ya[::-1]; za = za[::-1, :]
    if np.any(np.diff(xa) <= 0) or np.any(np.diff(ya) <= 0):
        return None, '网格坐标不是严格单调序列'
    return (xa, ya, za), ''


def _smooth_shape(source_shape, viewport_width, viewport_height):
    rows, columns = source_shape
    width = min(MAX_SMOOTH_WIDTH, max(columns, int(viewport_width or columns * 8)))
    height = min(MAX_SMOOTH_HEIGHT, max(rows, int(viewport_height or rows * 8)))
    pixels = width * height
    if pixels > MAX_SMOOTH_PIXELS:
        factor = (MAX_SMOOTH_PIXELS / pixels) ** .5
        width = max(columns, int(width * factor))
        height = max(rows, int(height * factor))
    return width, height


def bilinear_scalar_field(x_grid, y_grid, values, viewport_width=0, viewport_height=0):
    """Interpolate scalar values only; never extrapolate or bridge invalid cells."""
    normalized, reason = _rectilinear_axes(x_grid, y_grid, values)
    if normalized is None:
        return None, reason
    xa, ya, za = normalized
    width, height = _smooth_shape(za.shape, viewport_width, viewport_height)
    target_x = np.linspace(xa[0], xa[-1], width)
    target_y = np.linspace(ya[0], ya[-1], height)
    ix = np.clip(np.searchsorted(xa, target_x, side='right') - 1, 0, len(xa) - 2)
    iy = np.clip(np.searchsorted(ya, target_y, side='right') - 1, 0, len(ya) - 2)
    dx = xa[ix + 1] - xa[ix]
    dy = ya[iy + 1] - ya[iy]
    wx = (target_x - xa[ix]) / dx
    wy = (target_y - ya[iy]) / dy
    x0, x1 = ix[None, :], (ix + 1)[None, :]
    y0, y1 = iy[:, None], (iy + 1)[:, None]
    z00, z10 = za[y0, x0], za[y0, x1]
    z01, z11 = za[y1, x0], za[y1, x1]
    valid = np.isfinite(z00) & np.isfinite(z10) & np.isfinite(z01) & np.isfinite(z11)
    wx2, wy2 = wx[None, :], wy[:, None]
    dense = ((1. - wx2) * (1. - wy2) * z00 + wx2 * (1. - wy2) * z10 +
             (1. - wx2) * wy2 * z01 + wx2 * wy2 * z11)
    dense[~valid] = np.nan
    masked = np.ma.masked_where(~np.isfinite(dense) | (dense <= 0), dense)
    return SmoothScalarField(masked, (float(xa[0]), float(xa[-1]), float(ya[0]), float(ya[-1])), za.shape), ''


class SmoothFieldCache:
    """Small LRU cache for display samples; source result arrays stay untouched."""

    def __init__(self, max_entries=8):
        self.max_entries = max(1, int(max_entries))
        self._entries = OrderedDict()

    def clear(self):
        self._entries.clear()

    def get(self, key, x_grid, y_grid, values, viewport_width=0, viewport_height=0):
        shape = _smooth_shape(np.asarray(values).shape, viewport_width, viewport_height)
        cache_key = (key, id(x_grid), id(y_grid), id(values), shape)
        if cache_key in self._entries:
            self._entries.move_to_end(cache_key)
            return self._entries[cache_key]
        result = bilinear_scalar_field(x_grid, y_grid, values, *shape)
        self._entries[cache_key] = result
        self._entries.move_to_end(cache_key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
        return result


def concentration_colormap(layer_id, palette_id, opacity=1.0):
    """Shared static/dynamic colour transfer; values and scale stay untouched."""
    import numpy as np
    from matplotlib import colormaps
    from matplotlib.colors import LinearSegmentedColormap, ListedColormap
    if palette_id == 'purple':
        base = LinearSegmentedColormap.from_list('m6_purple', ('#fff7fb', '#d4b9da', '#c51b8a', '#7a0177'))
    elif palette_id == 'orange':
        base = LinearSegmentedColormap.from_list('m6_orange', ('#ffffe5', '#fee391', '#fec44f', '#d95f0e'))
    else:
        base = colormaps['YlOrRd' if layer_id == 'h2s' else 'viridis']
    colors = base.resampled(256)(np.linspace(0., 1., 256))
    colors[:, 3] = (np.linspace(0., 1., 256) ** .7) * max(0., min(1., float(opacity)))
    return ListedColormap(colors, name=f'm6_{layer_id}_{palette_id}')
def draw_overview(page,reset_view=False):
    from .visual_theme import style_matplotlib_figure
    from .gas_contours import cloud_data, display_data, gas_levels
    owner=(str(page.host.session.path),page.region_key)
    previous=page._view_limits if getattr(page,'_viewport_owner',None)==owner else None
    page._viewport_owner=owner
    page._gas_label_jobs = []
    page.fig.clear(); page.ax = ax = map_axes(page.fig)
    c = page.context
    if c is None:
        update_type_legend(page.type_legend)
        ax.set_axis_off()
        ax.text(.5, .5, 'GIS空间展示区域\n暂无基础空间资料\n请先在模块1登记区域与地图', ha='center', va='center', transform=ax.transAxes, fontproperties=page.font)
        style_matplotlib_figure(page.fig); page.canvas.draw_idle(); return
    import numpy as np
    from matplotlib.patches import Rectangle, Polygon, Ellipse
    from matplotlib.ticker import FuncFormatter
    values = page.values(); available = page.available()
    def alpha(key):
        return (1 - values[key]['transparency'] / 100) if available.get(key, False) and values[key]['visible'] else 0
    a = alpha('base_map')
    if a:
        # Use the original raster grid, just as M1 does.  Engineering metres
        # remain axis labels and are converted centrally by CoordinateFrame.
        ax.imshow(page.raster, extent=c.frame.raster_extent, origin='upper',
                  alpha=1.0 if values['base_map']['transparency'] == 0 else a,
                  interpolation='lanczos', resample=True, zorder=0)
    page.result_artists = {}
    page.result_opacity = {}
    page.result_contours = {}
    page.result_contour_labels = {}
    page.result_contour_fields = {}
    contour_fields = {}
    gas_label_jobs = []
    smooth_issue = ''
    result = page.static_result
    if result:
        from matplotlib.colors import PowerNorm
        for key in ('gas', 'gas_mass', 'h2s'):
            a = alpha(key)
            if not a or key not in result.layers:
                continue
            layer = result.layers[key]
            # Cloud rendering deliberately stays on the verified native field,
            # unit, norm and colourbar used before V0.5.40.  The engineering
            # vol% transform belongs to the contour branch below only.
            display_values, display_unit = cloud_data(layer)
            xd, yd = c.frame.local_grid_to_display(layer.x_m, layer.y_m)
            field = np.ma.masked_where(~np.isfinite(display_values) | (display_values == 0), display_values)
            if field.count() == 0:
                continue
            # Preserve every positive source value while letting values close
            # to the source minimum fade into the map.  This is a colour/alpha
            # transfer only; the native matrix and colourbar limits are exact.
            palette_key = getattr(page, 'palette_key', page.region_key)
            palette_id = page.preferences.palette(palette_key, key) if page.preferences else 'multicolor'
            cmap = concentration_colormap(key, palette_id, a)
            norm = PowerNorm(gamma=.25, vmin=0., vmax=float(np.nanmax(display_values)))
            smooth = page.preferences.smoothing(palette_key, key) if page.preferences else True
            smoothed = None
            if smooth:
                smoothed, reason = page.smooth_cache.get(
                    (result.task_id, key, display_unit), xd, yd, display_values,
                    page.canvas.width(), page.canvas.height())
                if reason:smooth_issue = reason
            if smoothed is not None:
                artist = ax.imshow(smoothed.values, extent=smoothed.extent, origin='lower',
                                   interpolation='nearest', cmap=cmap, norm=norm, zorder=1)
                contour_fields[key] = _contour_samples(smoothed)
            else:
                artist = ax.pcolormesh(xd, yd, field, shading='nearest', cmap=cmap,
                                       norm=norm, zorder=1)
                contour_fields[key] = (xd, yd, np.ma.masked_invalid(display_values))
            page.result_artists[key] = artist
            page.result_opacity[key] = a
            bar = map_colorbar(page.fig,artist)
            label = f'H$_2$S浓度云图（{display_unit}）' if key == 'h2s' else f'{layer.title}（{display_unit}）'
            bar.set_label(label, fontproperties=page.font)
            bar.ax.tick_params(labelsize=8)

        if alpha('contours'):
            contour_keys = [key for key in ('gas', 'gas_mass', 'h2s')
                            if key in result.layers and values[key]['visible']]
            if not contour_keys:
                contour_keys = ['h2s'] if 'h2s' in result.layers else (['gas'] if 'gas' in result.layers else ['gas_mass'])
            for key in contour_keys:
                layer = result.layers[key]
                display_values, display_unit, volume = display_data(layer)
                maximum = float(np.nanmax(display_values))
                if maximum <= 0:
                    continue
                contour_x, contour_y, contour_values = contour_fields.get(key, (None, None, None))
                if contour_values is None:
                    xd, yd = c.frame.local_grid_to_display(layer.x_m, layer.y_m)
                    contour_x, contour_y = xd, yd
                    contour_values = np.ma.masked_invalid(display_values)
                elif volume:
                    # Reuse the cloud's exact bilinear native field, then make
                    # the single linear unit transform.  This keeps both paths
                    # spatially identical while their display scales remain
                    # independent and prevents a second interpolation pass.
                    contour_values = np.ma.asarray(contour_values) * layer.volume_percent_factor
                count = page.contour_count_for(key) if hasattr(page, 'contour_count_for') else 5
                fixed_specs = fixed_contour_specs(getattr(layer, 'fixed_thresholds', ()))
                if volume:
                    ordinary = gas_levels(contour_values, count)
                    finite = np.ma.masked_invalid(contour_values).compressed()
                    lfl = layer.lfl_vol_percent
                    fixed_specs = ((lfl, 'LFL'),) if lfl and finite.min() < lfl < finite.max() else ()
                    levels = np.array(sorted(set(ordinary.tolist()+[v for v,_ in fixed_specs])))
                else:
                    levels = display_contour_levels(contour_values, count, fixed_specs)
                if not len(levels):
                    continue
                palette_key = getattr(page, 'palette_key', page.region_key)
                palette_id = page.preferences.palette(palette_key, key) if page.preferences else 'multicolor'
                cmap = concentration_colormap(key, palette_id, 1.0)
                native_maximum = float(np.nanmax(layer.values))
                norm = PowerNorm(gamma=.25, vmin=0., vmax=native_maximum if volume else maximum)
                colours = [cmap(norm(float(level) / layer.volume_percent_factor if volume else float(level)))
                           for level in levels]
                widths = [2.1 if any(level == v for v,_ in fixed_specs) else 1.35 for level in levels]
                contour = ax.contour(contour_x, contour_y, contour_values, levels=levels,
                                     colors=colours, linewidths=widths,
                                     alpha=alpha('contours'), zorder=3)
                from matplotlib import patheffects
                contour.set_path_effects((patheffects.Stroke(linewidth=2.4, foreground=(1, 1, 1, .58)),
                                          patheffects.Normal()))
                labels_visible = bool(alpha('contour_labels'))
                if volume:
                    contour.set_path_effects((
                        patheffects.Stroke(linewidth=3.0,foreground=(.12,.17,.22,.40)),
                        patheffects.Stroke(linewidth=2.2,foreground=(1,1,1,.70)),
                        patheffects.Normal()))
                    page.result_contours[key] = contour
                    page.result_contour_labels[key] = ()
                    contour.m6_value_labels=[];contour.m6_label_values=();contour.m6_label_texts=()
                    if fixed_specs:
                        from matplotlib.lines import Line2D
                        v=fixed_specs[0][0]
                        ax.legend(handles=[Line2D([],[],color=cmap(norm(v)),linewidth=2.1,
                                  label=f'LFL {v:.3f} vol%（工程估计）')],
                                  loc='upper right',prop=page.font,fontsize=7)
                    if labels_visible:
                        gas_label_jobs.append((key,contour,colours,fixed_specs))
                    continue
                scientific = any(abs(float(level)) >= 1000 or 0 < abs(float(level)) < .01
                                 for level in levels)
                fixed_names = {
                    index: next((name for fixed, name in fixed_specs
                                 if name and np.isclose(level, fixed, rtol=1e-9, atol=0.)), '')
                    for index, level in enumerate(levels)
                }
                # Fixed engineering thresholds are labelled first.  Every
                # remaining generated level then receives one label on its
                # longest representative segment; fragmented pieces are not
                # redundantly labelled.
                label_indexes = sorted(range(len(levels)),
                                       key=lambda index: (not bool(fixed_names[index]), index))
                labels = []
                label_values = []
                seen_label_ids = set()
                occupied = []
                if result.source_xy_m:
                    occupied.append(np.asarray(ax.transData.transform(
                        c.frame.local_to_display(*result.source_xy_m)), dtype=float))
                occupied.extend(np.asarray(ax.transData.transform(
                    c.frame.local_to_display(well.x_m, well.y_m)), dtype=float)
                                for well in c.wells)
                for ordinal, level_index in enumerate(label_indexes if labels_visible else ()):
                    segments = [segment for segment in contour.allsegs[int(level_index)] if len(segment) > 2]
                    if not segments:
                        continue
                    segment = max(segments, key=lambda points: float(np.sum(
                        np.hypot(np.diff(points[:, 0]), np.diff(points[:, 1])))))
                    position = _representative_contour_position(
                        segment, ordinal, occupied, ax.transData)
                    if position is None:
                        continue
                    level = float(levels[int(level_index)])
                    text = _contour_label(level, layer.unit, scientific, fixed_names[level_index])
                    created = ax.clabel(contour, levels=[level], manual=[position],
                                        fmt={level: text}, colors=[colours[int(level_index)]],
                                        # Inline labels physically cut gaps out
                                        # of the contour path.  Long value+unit
                                        # labels can therefore erase most of a
                                        # short plume contour.  Overlay text
                                        # without modifying the line artist.
                                        inline=False, inline_spacing=2, fontsize=6.5,
                                        use_clabeltext=True, rightside_up=True)
                    # ``ContourSet.clabel`` returns the complete accumulated
                    # label list on each call, not only the labels just added.
                    # Keep exactly one newly-created label for this level so
                    # the verification metadata mirrors what is on the map.
                    new_labels = [label for label in created if id(label) not in seen_label_ids]
                    seen_label_ids.update(id(label) for label in created)
                    for label in new_labels[:1]:
                        label.set_clip_on(True)
                        label.set_zorder(5)
                        label.set_path_effects((
                            patheffects.Stroke(linewidth=2.5, foreground=(1, 1, 1, .92)),
                            patheffects.SimpleLineShadow(offset=(.5, -.5), alpha=.35),
                            patheffects.Normal(),
                        ))
                        labels.append(label)
                        label_values.append(level)
                contour.m6_value_labels = labels
                contour.m6_label_values = tuple(label_values)
                contour.m6_label_texts = tuple(label.get_text() for label in labels)
                page.result_contours[key] = contour
                page.result_contour_labels[key] = tuple(labels)
        page.result_contour_fields = contour_fields
    if hasattr(page, 'update_smoothing_notice'):
        page.update_smoothing_notice(smooth_issue)
    page.vce_layer.draw(ax,alpha('overpressure'),bool(alpha('contours')),bool(alpha('contour_labels')))
    a = alpha('boundary')
    if a:
        ax.add_patch(Rectangle((0, 0), c.frame.pixel_width, c.frame.pixel_height,
                               fill=False, edgecolor='#18a999', linewidth=2, alpha=a))
    a = alpha('wells')
    if a:
        points=[c.frame.local_to_display(p.x_m,p.y_m) for p in c.wells]
        ax.scatter([p[0] for p in points], [p[1] for p in points], color='#1d3557', edgecolor='white', s=55, alpha=a, zorder=5)
        for p in c.wells:
            ax.annotate(p.well_name, c.frame.local_to_display(p.x_m,p.y_m), xytext=(5, 5), textcoords='offset points', fontproperties=page.font, alpha=a)
    for key, records in (('population', c.populations), ('targets', c.targets)):
        a = alpha(key)
        if not a: continue
        for record in records:
            color=region_color(record)
            g=record.geometry;points=[c.frame.local_to_display(p.x_m,p.y_m) for p in g.points]
            if g.shape=='point':
                ax.scatter(*points[0],color=color,edgecolor='white',s=60,marker='D',alpha=a,zorder=8)
            else:
                if g.shape=='circle':
                    rx=g.radius_m/(c.frame.xmax-c.frame.xmin)*c.frame.pixel_width
                    ry=g.radius_m/(c.frame.ymax-c.frame.ymin)*c.frame.pixel_height
                    patch=Ellipse(points[0],2*rx,2*ry)
                else: patch=Polygon(points,closed=True)
                from matplotlib.colors import to_rgba
                # V199 base fill is 30%; the existing user transparency and
                # persistence remain multiplicative and otherwise unchanged.
                patch.set_facecolor(to_rgba(color,REGION_FILL_OPACITY*a));patch.set_edgecolor(to_rgba(color,a))
                patch.set_linewidth(1.8);patch.set_linestyle('--' if key=='targets' else '-')
                patch.set_zorder(3.5 if key=='targets' else 3)
                patch.set_gid(key+':'+(record.target_id if key=='targets' else record.population_id))
                ax.add_patch(patch)
                if key=='targets':ax.scatter(*points[0],color=color,edgecolor='white',s=36,marker='D',alpha=a,zorder=8)
            ax.annotate(record.name,points[0],xytext=(4,8 if key=='targets' else -14),textcoords='offset points',
                        fontproperties=page.font,color=color,alpha=a,bbox=dict(facecolor='white',alpha=.85,edgecolor='none'),zorder=9)
    update_type_legend(page.type_legend,c.populations if alpha('population') else (),c.targets if alpha('targets') else ())
    a = alpha('source')
    if a:
        point=c.frame.local_to_display(*page.source)
        ax.scatter(*point, marker='*', s=180, color='#d62828', edgecolor='white', alpha=a, zorder=6)
        ax.annotate('泄漏点', point, xytext=(7, -15), textcoords='offset points', fontproperties=page.font, alpha=a)
    a = alpha('wind')
    if a:
        wx, wy, speed = page.wind
        # Visual arrow length only; XY direction is already in the verified M1 frame.
        length = .12 * min(c.frame.xmax-c.frame.xmin, c.frame.ymax-c.frame.ymin)
        x = c.frame.xmin + .15 * (c.frame.xmax-c.frame.xmin)
        y = c.frame.ymin + .78 * (c.frame.ymax-c.frame.ymin)
        start=c.frame.local_to_display(x,y)
        end=c.frame.local_to_display(x+length*wx/speed,y+length*wy/speed)
        ax.annotate('', xy=end, xytext=start,
                    arrowprops=dict(arrowstyle='->', color='#0077b6', alpha=a, lw=2), zorder=7)
        ax.annotate(f'风吹向 · {speed:g} m/s', start, xytext=(5, 8), textcoords='offset points', fontproperties=page.font, alpha=a)
    if previous is None:
        ax.set_xlim(0, c.frame.pixel_width); ax.set_ylim(0, c.frame.pixel_height)
    else:
        ax.set_xlim(*previous[0]);ax.set_ylim(*previous[1])
    metric(ax,c.frame)
    ax.set_anchor('C')
    ax.margins(0)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f'{c.frame.display_to_local(float(value), 0.0)[0]:g}'))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f'{c.frame.display_to_local(0.0, float(value))[1]:g}'))
    ax.set_xlabel('X（m，向东）', fontproperties=page.font); ax.set_ylabel('Y（m，向北）', fontproperties=page.font)
    ax.set_title(c.name+' · 综合态势', fontproperties=page.font)
    style_matplotlib_figure(page.fig)
    page._gas_label_jobs = gas_label_jobs
    if gas_label_jobs:
        _place_gas_labels(page, gas_label_jobs)
    page._store_view();page.canvas.draw_idle()


def _place_gas_labels(page, jobs):
    """Label real paths after final axes geometry; never cut/remove line paths."""
    from matplotlib import patheffects
    ax = page.ax
    ax.apply_aspect()
    renderer = page.canvas.get_renderer()
    occupied = [text.get_window_extent(renderer).expanded(1.2,1.4) for text in ax.texts if text.get_visible()]
    legend=ax.get_legend()
    if legend:occupied.append(legend.get_window_extent(renderer).expanded(1.1,1.2))
    bounds=ax.get_window_extent(renderer)
    from matplotlib.transforms import Bbox
    if page.source is not None:
        sx,sy=ax.transData.transform(page.context.frame.local_to_display(*page.source))
        occupied.append(Bbox.from_extents(sx-24,sy-24,sx+24,sy+24))
    for key, contour, colours, fixed in jobs:
        labels=[];recorded=[]
        order=sorted(range(len(contour.levels)),key=lambda i:(not any(contour.levels[i]==v for v,_ in fixed),-contour.levels[i]))
        for i in order:
            level=float(contour.levels[i]);name=next((n for v,n in fixed if level==v),'')
            # Retain the 5% curve, only suppress its text near the exact LFL.
            if not name and level==5. and any(abs(v-5.)<.25 for v,_ in fixed):continue
            text=f'LFL {level:.3f} vol%' if name else f'{level:.3g} vol%'
            segments=[s for s in contour.allsegs[i] if len(s)>3]
            segments.sort(key=lambda s:np.hypot(*np.diff(s,axis=0).T).sum(),reverse=True)
            placed=False
            for segment in segments[:2]:
                pixels=ax.transData.transform(segment)
                lengths=np.r_[0.,np.cumsum(np.hypot(*np.diff(pixels,axis=0).T))]
                if lengths[-1]<30:continue
                # Spread candidates along physical screen arc length.
                for f in (.5,.3,.7,.15,.85,.4,.6,.2,.8,.1,.9):
                    j=min(max(1,int(np.searchsorted(lengths,lengths[-1]*f))),len(segment)-2)
                    dx,dy=pixels[j+1]-pixels[j-1]
                    angle=(np.degrees(np.arctan2(dy,dx))+90)%180-90
                    label=ax.text(*segment[j],text,color=colours[i],fontsize=7,
                                  ha='center',va='center',rotation=angle,rotation_mode='anchor',
                                  clip_on=True,zorder=5)
                    box=label.get_window_extent(renderer).expanded(1.12,1.35)
                    inside=(bounds.x0+5<box.x0 and box.x1<bounds.x1-5 and
                            bounds.y0+5<box.y0 and box.y1<bounds.y1-5)
                    if not inside or any(box.overlaps(other) for other in occupied):
                        label.remove();continue
                    label.set_path_effects([patheffects.Stroke(linewidth=3.0,foreground='white'),
                                           patheffects.Stroke(linewidth=1.0,foreground='#253244'),
                                           patheffects.Normal()])
                    labels.append(label);recorded.append(level);occupied.append(box);placed=True;break
                if placed:break
        contour.m6_value_labels=labels;contour.m6_label_values=tuple(recorded)
        contour.m6_label_texts=tuple(t.get_text() for t in labels)
        page.result_contour_labels[key]=tuple(labels)


def refresh_gas_labels(page):
    jobs=getattr(page,'_gas_label_jobs',())
    if not jobs:return
    for key,contour,*_ in jobs:
        for label in contour.m6_value_labels:label.remove()
        contour.m6_value_labels=[]
    _place_gas_labels(page,jobs)
    page.canvas.draw_idle()
