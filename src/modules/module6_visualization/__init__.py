"""Module 6 phase 1: read-only presentation, not consequence recomputation."""
from .contracts import DisplayView, DisplayTrace, DisplayError, Threshold, Marker, DISPLAY_VERSION
from .adapters import (adapt_steady_h2s, adapt_dynamic_h2s, adapt_receptor_series,
                       adapt_flammable_slice, adapt_m4_publication, adapt_m4_distances, adapt_risk)
from .presentation import export_view, render_view, write_gallery, plane_grid, sampled_arrivals, sampled_threshold_extent

__all__ = ['DisplayView','DisplayTrace','DisplayError','Threshold','Marker','DISPLAY_VERSION',
           'adapt_steady_h2s','adapt_dynamic_h2s','adapt_receptor_series','adapt_flammable_slice',
           'adapt_m4_publication','adapt_m4_distances','adapt_risk','export_view','render_view',
           'write_gallery','plane_grid','sampled_arrivals','sampled_threshold_extent']
