"""Shared M6 F-N presentation. Criteria backgrounds never judge a result."""
import numpy as np
from matplotlib.ticker import LogLocator, LogFormatterMathtext, NullFormatter
from .visual_theme import style_matplotlib_figure


def setup_fn_axes(ax, font):
    ax.set_xscale('log'); ax.set_yscale('log')
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_locator(LogLocator(base=10))
        axis.set_major_formatter(LogFormatterMathtext(base=10, labelOnlyBase=True))
        axis.set_minor_formatter(NullFormatter())
        # tick_params sets the font for future ticks as well as current ticks,
        # so resizing a log axis cannot bring back a different default family.
        axis.set_tick_params(which='both', labelfontfamily=font.get_family())
    ax.set_xlabel('死亡人数 N（人）', fontproperties=font)
    ax.set_ylabel('累计频率 F（次/年）', fontproperties=font)
    ax.grid(True, alpha=.25)


def draw_fn_background(ax, criteria, positive):
    """Use exactly the saved ordinary social-risk criteria, without comparison."""
    if criteria is None or criteria.approval_status != 'approved':
        return False
    from modules.module5_risk.phase2_policy import fn_bounds
    pts = criteria.fn_control_points
    xs = np.arange(1, 1001)
    bounds = np.array([fn_bounds(int(n), criteria) for n in xs])
    lo, hi = bounds[:, 0], bounds[:, 1]
    ymin = min([float(lo.min())] + list(positive)) / 10
    ymax = max([float(hi.max())] + list(positive)) * 10
    ax.fill_between(xs, ymin, lo, color='#d5eee7', alpha=.75, label='可接受区')
    ax.fill_between(xs, lo, hi, color='#fff1bb', alpha=.75, label='ALARP区')
    ax.fill_between(xs, hi, ymax, color='#f5d6d6', alpha=.75, label='不可接受区')
    ax.set_ylim(ymin, ymax)
    ax.plot([p.n for p in pts], [p.lower_a_inv for p in pts], color='#0f766e', label='可接受边界')
    ax.plot([p.n for p in pts], [p.upper_a_inv for p in pts], color='#dc2626', label='不可接受边界')
    return True


def fn_line_style(many):
    return dict(color='#934431' if many else '#2563eb', linestyle='-' if many else '--')


def _update_fn_legend(fig, ax, font):
    if ax.get_legend_handles_labels()[0]:
        compact = fig.get_figwidth() < 6
        legend = ax.get_legend()
        if legend is not None and getattr(ax, '_fn_compact_legend', None) == compact:
            return
        legend_font = font.copy()
        if compact: legend_font.set_size(8)
        ax.legend(prop=legend_font, ncols=2 if compact else 3, loc='upper right',
                  columnspacing=.8, labelspacing=.2, handlelength=1.6)
        ax._fn_compact_legend = compact


def finish_fn_plot(fig, ax, font, *, light=False, xmax=1000):
    ax.set_xlim(.8, xmax)
    _update_fn_legend(fig, ax, font)
    # The overlay splitter can resize just this canvas without reloading data.
    # Refresh presentation only; do not reset axes limits or plotted values.
    previous = getattr(fig, '_fn_legend_resize_cid', None)
    if previous is not None:
        fig.canvas.mpl_disconnect(previous)
    def resized(event):
        if ax not in fig.axes:
            return
        _update_fn_legend(fig, ax, font)
        style_matplotlib_figure(fig, 'light' if light else None)
        fig.canvas.draw_idle()
    fig._fn_legend_resize_cid = fig.canvas.mpl_connect('resize_event', resized)
    style_matplotlib_figure(fig, 'light' if light else None)
