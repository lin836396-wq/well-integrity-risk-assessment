"""Jet-fire presentation only: colours and the saved scalar contour envelope."""
import numpy as np
from contourpy import contour_generator
from matplotlib.colors import LinearSegmentedColormap, ListedColormap
from matplotlib.path import Path
from matplotlib.collections import QuadMesh

PALETTES = (('red_blue', '红—蓝'), ('red_light', '红—浅红'))


class JetAlphaMesh(QuadMesh):
    """Composite the existing Gouraud mesh once, avoiding alpha triangle seams.

    Both passes use identical raw nodes, transforms and clip paths. The second
    pass paints vertex opacity as opaque grey, then supplies only the final
    alpha channel. No scalar/grid/unknown-point interpolation is added.
    Buffers live only for this draw; nothing is retained across results.
    """

    def draw(self, renderer):
        if not self.get_visible():
            return
        from matplotlib.backends.backend_agg import RendererAgg
        width, height = renderer.get_canvas_width_height()
        palette = self.cmap
        colors = palette(np.linspace(0, 1, palette.N))
        opaque = colors.copy(); opaque[:, 3] = 1
        alpha_colors = np.ones_like(colors); alpha_colors[:, :3] = colors[:, 3, None]
        layer = RendererAgg(int(width), int(height), self.figure.dpi)
        try:
            self.set_cmap(ListedColormap(opaque).with_extremes(bad=(0,0,0,0)))
            super().draw(layer)
            rgba = np.asarray(layer.buffer_rgba()).copy()
            layer.clear()
            self.set_cmap(ListedColormap(alpha_colors).with_extremes(bad=(0,0,0,0)))
            super().draw(layer)
            alpha = np.asarray(layer.buffer_rgba())[:, :, 0].astype(float) / 255
            rgba[:, :, 3] = np.rint(rgba[:, :, 3] * alpha).astype(np.uint8)
        finally:
            self.set_cmap(palette)
            self.update_scalarmappable()
        gc = renderer.new_gc()
        try:
            renderer.draw_image(gc, 0, 0, rgba[::-1])
        finally:
            gc.restore()


def colour_map(palette='red_blue'):
    # Ascending radiation. These stops do not alter the existing LogNorm.
    stops = ('#1761d1', '#00d4e8', '#ffe530', '#ff8c16', '#e31a1c')
    if palette == 'red_light':
        stops = ('#ffe5e5', '#e31a1c')
    return LinearSegmentedColormap.from_list(palette, stops, N=256)


def contour_envelope(x, y, values, threshold):
    """Same raw-node marching squares as contour lines, including masked holes.

    OuterCode rings preserve the winding of holes. Open contours terminate at
    the actual domain edge; no circle fitting, guessed radius or extrapolation.
    corner_mask=False excludes every quad touching an unknown node.
    """
    values = np.ma.masked_invalid(values)
    valid = values.compressed()
    if not valid.size or valid.max() < threshold:
        return None
    generator = contour_generator(x=x, y=y, z=values, corner_mask=False,
                                  fill_type='OuterCode')
    # Include plateaus exactly at the threshold; one ULP only resolves the
    # filled-contour half-open interval, without shifting a physical boundary.
    vertices, codes = generator.filled(np.nextafter(float(threshold), -np.inf),
                                       np.nextafter(float(valid.max()), np.inf))
    paths = [Path(points, kinds) for points, kinds in zip(vertices, codes) if len(points)]
    return Path.make_compound_path(*paths) if paths else None


def display_colour_map(palette, norm, threshold, opacity):
    """Gentle fade only inside the valid low edge; contours stay fully opaque."""
    colors = colour_map(palette)(np.linspace(0, 1, 256))
    edge = float(np.clip(norm(threshold), 0, 1))
    span = min(.12, max(1 - edge, 1e-12))
    inner = np.clip((np.linspace(0, 1, 256) - edge) / span, 0, 1)
    colors[:, 3] = opacity * (.30 + .70 * inner)
    return ListedColormap(colors, name=palette + '_edge_fade').with_extremes(bad=(0, 0, 0, 0))
