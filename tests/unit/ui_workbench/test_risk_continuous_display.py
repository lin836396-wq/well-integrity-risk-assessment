import numpy as np
import pytest
from leak_risk_desktop.risk_display import (continuous_risk_field,risk_contour_levels,
    parse_risk_levels,risk_colour_limits,risk_colour_map,format_risk_label)

def field(z):
    y,x=np.indices(z.shape);return continuous_risk_field(x[0]+.5,y[:,0]+.5,z,(0,z.shape[1],0,z.shape[0]),(151,151))[0]

def test_small_unknown_hole_fills_but_zero_and_source_data_survive():
    z=np.ones((9,9))*1e-6;z[4,4]=np.nan;z[0,0]=0;original=z.copy()
    f=field(z);ix=np.argmin(abs(f.x-4.5));iy=np.argmin(abs(f.y-4.5))
    assert not f.values.mask[iy,ix] and f.estimated[iy,ix]
    assert f.values[iy,ix]==pytest.approx(1e-6)
    assert np.all(f.values[(f.y<1)[:,None]&(f.x<1)[None,:]]==0)
    assert np.array_equal(z,original,equal_nan=True)
    assert f.original_zero.sum()==1 and f.original_valid.sum()==80

def test_unsupported_large_hole_is_not_invented_or_negative():
    z=np.ones((21,21));z[5:16,5:16]=np.nan;f=field(z)
    assert f.values.mask[len(f.y)//2,len(f.x)//2]
    assert f.values.min()>=0 and f.values.max()<=1+1e-14

def test_outer_estimates_are_bounded_and_decay_not_constant_copy():
    f=field(np.ones((4,4)))
    assert f.x[0]==0 and f.x[-1]==4 and f.y[-1]==4
    assert f.estimated[0,0] and f.values[0,0]<f.values[1,1]<1

def test_two_peaks_preserve_valley_without_new_remote_maximum():
    y,x=np.indices((31,41));z=np.exp(-((x-10)**2+(y-15)**2)/12)+.8*np.exp(-((x-30)**2+(y-15)**2)/12)
    f=field(z);row=f.values[np.argmin(abs(f.y-15.5))]
    peaks=np.flatnonzero((row[1:-1]>row[:-2])&(row[1:-1]>row[2:]))+1
    assert len(peaks)==2 and f.values.max()<=z.max()*(1+1e-14)

def test_counts_custom_and_colour_floor_are_independent():
    z=np.array([[0,2.22e-22],[1e-7,2e-6]])
    assert risk_colour_limits(z)==(2e-10,2e-6)
    for n in (3,5,7,10):assert len(risk_contour_levels(z,n))==n
    assert parse_risk_levels('1e-7，1e-8;1e-7')==(1e-8,1e-7)
    assert risk_contour_levels(z,5,[1e-8,1e-7,4e-6])==[1e-8,1e-7]
    for text in ('','NaN','0','-1','abc','inf'):
        with pytest.raises(ValueError):parse_risk_levels(text)


def test_shared_colour_map_is_monotonic_and_label_uses_mathtext():
    cmap=risk_colour_map();low,mid,high=(cmap(v)[:3] for v in (0.,.55,1.))
    assert low[0]>.9 and low[1]>.8 and low[2]<.55
    assert mid[0]>.9 and mid[1]>.3 and mid[1]<low[1]
    assert high[0]>.85 and high[1]<.2 and high[2]<.2
    assert format_risk_label(1e-6)==r'$1.0\times10^{-6}$ 次/年'

def test_all_zero_unknown_and_degenerate_inputs():
    f=field(np.zeros((4,4)));assert f.values.count()==f.values.size and f.values.max()==0
    assert risk_contour_levels(f.values)==[]
    assert field(np.full((4,4),np.nan)) is None
    assert field(np.ones((1,4))) is None

def test_nonuniform_coordinates_orientation_and_budget():
    x=np.array([.5,1.5,3.,5.]);y=np.array([.5,1.5,3.]);z=np.tile(x,(3,1))
    f,reason=continuous_risk_field(x,y,z,(0,6,0,4),(4000,3000),(.1,.1))
    assert not reason and f.values.size<=320000
    assert f.values[f.values.shape[0]//2,-1]>f.values[f.values.shape[0]//2,0]

def test_single_line_of_valid_neighbours_cannot_fill_unknown():
    z=np.full((9,9),np.nan);z[4,:]=1
    f=field(z);row=np.argmin(abs(f.y-3))
    assert f.values.mask[row].all()
