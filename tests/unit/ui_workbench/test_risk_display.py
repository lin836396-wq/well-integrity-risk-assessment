import numpy as np

from leak_risk_desktop.risk_display import risk_display_field, display_shape


def source_indices(dense, source):
    return [int(np.flatnonzero(np.isclose(dense, value, rtol=0, atol=1e-12))[0])
            for value in source]


def test_complete_regular_field_uses_shape_preserving_pchip_and_keeps_samples():
    x=np.array([50.,150.,250.,350.]);y=np.array([25.,75.,125.])
    z=np.array([[0.,1e-9,2e-9,3e-9],[1e-9,2e-9,4e-9,5e-9],[2e-9,3e-9,5e-9,8e-9]])
    field,reason=risk_display_field(x,y,z,(401,241))
    assert not reason and field.method=='pchip'
    xi,yi=source_indices(field.x,x),source_indices(field.y,y)
    assert np.allclose(field.values[np.ix_(yi,xi)],z,rtol=1e-12,atol=1e-20)
    assert field.values.min()>=z.min() and field.values.max()<=z.max()
    assert field.x[0]==x[0] and field.x[-1]==x[-1]
    assert field.y[0]==y[0] and field.y[-1]==y[-1]


def test_unknown_cell_forces_bilinear_and_remains_a_masked_hole():
    x=np.arange(4.,dtype=float);y=np.arange(4.,dtype=float)
    z=np.arange(16.,dtype=float).reshape(4,4);z[1,1]=np.nan
    field,reason=risk_display_field(x,y,z,(121,121))
    assert not reason and field.method=='bilinear'
    xi,yi=source_indices(field.x,x),source_indices(field.y,y)
    assert field.values.mask[yi[1],xi[1]]
    assert field.values.mask.any()
    assert np.all(field.values.compressed()>=0)


def test_small_grid_uses_bilinear_without_peak_or_negative_overshoot():
    x=np.array([5.,15.]);y=np.array([10.,20.]);z=np.array([[0.,2.],[4.,8.]])
    field,reason=risk_display_field(x,y,z,(101,101))
    assert not reason and field.method=='bilinear'
    assert field.values.min()==0 and field.values.max()==8
    assert np.isclose(field.values[len(field.y)//2,len(field.x)//2],3.5)


def test_display_density_is_bounded_for_zoomed_high_dpi_view():
    width,height=display_shape((13,25),(3840,2160),(.05,.05))
    assert width<=720 and height<=480 and width*height<=320_000
