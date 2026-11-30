"""Display-only spatial smoothing; native concentration results stay exact."""

import numpy as np

from leak_risk_desktop.m6_map_canvas import SmoothFieldCache, bilinear_scalar_field


def mesh(x_axis, y_axis):
    return np.meshgrid(np.asarray(x_axis, dtype=float), np.asarray(y_axis, dtype=float))


def test_uniform_grid_bilinear_interpolates_scalar_not_colours():
    x, y = mesh((0., 2.), (0., 3.))
    values = 1. + 3. * x + 2. * y
    original = values.copy()
    smooth, reason = bilinear_scalar_field(x, y, values, 101, 81)
    assert not reason
    assert smooth.extent == (0., 2., 0., 3.)
    assert smooth.values.shape == (81, 101)
    assert smooth.values[40, 50] == 7.
    assert np.array_equal(values, original)


def test_nonuniform_rectangular_grid_uses_actual_coordinates():
    x, y = mesh((0., 1., 4.), (0., 2., 5.))
    values = 1. + 3. * x + 2. * y
    smooth, reason = bilinear_scalar_field(x, y, values, 81, 101)
    assert not reason
    expected_x = np.linspace(0., 4., 81)
    expected_y = np.linspace(0., 5., 101)
    expected = 1. + 3. * expected_x[None, :] + 2. * expected_y[:, None]
    assert np.allclose(smooth.values, expected)


def test_invalid_hole_is_not_filled_or_crossed():
    x, y = mesh((0., 1., 2.), (0., 1., 2.))
    values = 1. + x + y
    values[1, 1] = np.nan
    smooth, reason = bilinear_scalar_field(x, y, values, 61, 61)
    assert not reason
    assert smooth.values.mask.all()


def test_curvilinear_grid_falls_back_with_reason():
    x, y = mesh((0., 1., 2.), (0., 1., 2.))
    x[1, 1] += .2
    smooth, reason = bilinear_scalar_field(x, y, np.ones_like(x), 61, 61)
    assert smooth is None
    assert '矩形网格' in reason


def test_cache_is_bounded_and_reuses_current_field():
    x, y = mesh((0., 1.), (0., 1.))
    values = 1. + x + y
    cache = SmoothFieldCache(max_entries=2)
    first = cache.get(('task', 0), x, y, values, 80, 60)
    assert cache.get(('task', 0), x, y, values, 80, 60) is first
    cache.get(('task', 1), x, y, values, 80, 60)
    cache.get(('task', 2), x, y, values, 80, 60)
    assert len(cache._entries) == 2
    cache.clear()
    assert not cache._entries
