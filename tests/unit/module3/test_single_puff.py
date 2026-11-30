"""Independent formula/geometry references: no production helper builds expectations."""
from dataclasses import replace
import json
import math
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot
from modules.module3_dispersion.gaussian_puff.time_discretization import released_segment_at, TimeDiscretizationError
from modules.module3_dispersion.gaussian_puff.single_puff import (
    SinglePuffError, dispersion_parameters, prepare_single_puff,
    evaluate_single_puff_point as point, evaluate_single_puff_points as batch,
)
from modules.module3_dispersion.kernel import sigma_y_z, transform_to_wind_coordinates


@pytest.fixture
def snapshot():
    raw = json.loads((Path(__file__).parents[1]/'contracts/data/gaussian_puff_doc_v02.json').read_text(encoding='utf-8'))
    raw.update(release_start_time_s=5, release_stop_time_s=12, calculation_end_time_s=20,
               release_rate_kg_s=2, puff_release_interval_s=3,
               source_x_m=10, source_y_m=-20, source_height_m=7,
               wind_x_m_s=3, wind_y_m_s=4)
    raw.pop('output_times_s')
    return GaussianPuffInputSnapshot.model_validate(raw)


def independent_d(mass, age, xyz, *, source=(10, -20, 7), wind=(3, 4)):
    """03C (9)–(12), textbook math operations, separate from numpy implementation."""
    u = math.hypot(*wind)
    distance = u * age
    sy = .08 * distance / math.sqrt(1 + .0001 * distance)
    sz = .06 * distance / math.sqrt(1 + .0015 * distance)
    x = (wind[0]*(xyz[0]-source[0])+wind[1]*(xyz[1]-source[1]))/u
    y = (-wind[1]*(xyz[0]-source[0])+wind[0]*(xyz[1]-source[1]))/u
    direct = math.exp(-(xyz[2]-source[2])**2/(2*sz**2))
    mirror = math.exp(-(xyz[2]+source[2])**2/(2*sz**2))
    c = mass/((2*math.pi)**1.5*sy**2*sz)*math.exp(-(x-distance)**2/(2*sy**2))*math.exp(-y**2/(2*sy**2))*(direct+mirror)
    return c, direct, mirror


@pytest.mark.parametrize('xyz', [(50.5,34,7),(48,32,3),(50.5,34,0),(52,39,11),(10,-21,2)])
def test_independent_complete_formula(snapshot, xyz):
    segment = released_segment_at(snapshot, 20, 0)
    expected, _, _ = independent_d(6, 13.5, xyz)
    assert point(snapshot, segment, 20, xyz).mixture_kg_m3 == pytest.approx(expected, rel=2e-13, abs=0)


def test_center_and_distance(snapshot):
    p = prepare_single_puff(snapshot, released_segment_at(snapshot,20,0),20)
    assert (p.center_x_m,p.center_y_m,p.center_z_m) == (50.5,34,7)
    assert p.transport_distance_m == 67.5
    assert math.hypot(p.center_x_m-10,p.center_y_m+20) == 67.5
    assert p.sigma_x_m == p.sigma_y_m


def test_mass_linearity_requires_consistent_v20_state(snapshot):
    doubled = snapshot.model_copy(update={'release_rate_kg_s': 4})
    xyz = [(50.5,34,7),(48,32,3),(52,39,11)]
    original = batch(snapshot,released_segment_at(snapshot,20,0),20,xyz)
    changed = batch(doubled,released_segment_at(doubled,20,0),20,xyz)
    np.testing.assert_allclose(changed.mixture_kg_m3,2*original.mixture_kg_m3,rtol=2e-14,atol=0)
    with pytest.raises(SinglePuffError):
        point(snapshot,replace(released_segment_at(snapshot,20,0),mass_kg=12),20,xyz[0])


@pytest.mark.parametrize('offset', [1,3,8])
def test_horizontal_symmetry_and_decline(snapshot, offset):
    seg = released_segment_at(snapshot,20,0)
    # Equal global radius is equivalent under sigma_x == sigma_y.
    r = batch(snapshot,seg,20,[(50.5-offset,34,7),(50.5+offset,34,7),(50.5,34-offset,7),(50.5,34+offset,7)])
    np.testing.assert_allclose(r.mixture_kg_m3,r.mixture_kg_m3[0],rtol=2e-14,atol=0)
    assert r.mixture_kg_m3[0] < point(snapshot,seg,20,(50.5,34,7)).mixture_kg_m3


def test_mirror_non_degenerate_and_height(snapshot):
    seg = released_segment_at(snapshot,20,0)
    values = []
    for z in (1,3,7,11):
        expected, direct, mirror = independent_d(6,13.5,(50.5,34,z))
        actual = point(snapshot,seg,20,(50.5,34,z)).mixture_kg_m3
        assert direct > 0 and mirror > 0 and direct != mirror
        assert actual == pytest.approx(expected,rel=2e-13)
        assert actual > expected*direct/(direct+mirror)
        values.append(actual)
    assert len(set(values)) == 4


def test_ground_doubles_direct_term(snapshot):
    seg = released_segment_at(snapshot,20,0)
    expected,direct,mirror = independent_d(6,13.5,(50.5,34,0))
    assert direct == mirror
    assert point(snapshot,seg,20,(50.5,34,0)).mixture_kg_m3 == pytest.approx(expected,rel=2e-13)


def test_mathematical_front_and_upwind_tails(snapshot):
    seg = released_segment_at(snapshot,20,0)
    result = batch(snapshot,seg,20,[(53.5,38,7),(9.4,-20.8,7)])
    assert np.all(result.mixture_kg_m3 > 0)
    assert 'center_not_arrived' in result.point_flags[0]
    assert 'global_upwind_tail' in result.point_flags[1]
    assert 'near_source_warning' in result.point_flags[1]
    assert not np.any(result.numerical_underflow)


def test_far_tail_is_natural_underflow_not_cutoff(snapshot):
    seg = released_segment_at(snapshot,20,0)
    result = point(snapshot,seg,20,(1000,1000,7))
    assert result.mixture_kg_m3 == 0
    assert result.numerical_underflow is True
    # Formula exponent exceeds double exp range; no geometric clipping involved.
    assert (1000-50.5)**2/(2*(.08*67.5)**2) > 10000


def test_active_partial_mass_and_centroid(snapshot):
    seg = released_segment_at(snapshot,6,0)
    assert (seg.mass_kg,seg.representative_release_time_s,seg.age_s) == (2,5.5,.5)
    r = point(snapshot,seg,6,(11.5,-18,7))
    assert (r.parameters.center_x_m,r.parameters.center_y_m) == (11.5,-18)
    expected,_,_ = independent_d(2,.5,(11.5,-18,7))
    assert r.mixture_kg_m3 == pytest.approx(expected,rel=2e-13)


def test_post_stop_same_mass_moving_center(snapshot):
    s12, s20 = released_segment_at(snapshot,12,0),released_segment_at(snapshot,20,0)
    p12,p20 = prepare_single_puff(snapshot,s12,12),prepare_single_puff(snapshot,s20,20)
    assert s12.mass_kg == s20.mass_kg == 6
    assert s12.representative_release_time_s == s20.representative_release_time_s == 6.5
    assert s20.age_s-s12.age_s == 8
    assert (p20.center_x_m-p12.center_x_m,p20.center_y_m-p12.center_y_m) == (24,32)
    with pytest.raises(SinglePuffError): prepare_single_puff(snapshot,s12,20)


def test_scalar_batch_exact_and_repeated(snapshot):
    seg = released_segment_at(snapshot,20,0)
    xyz = [(50.5,34,7),(48,32,3),(52,39,11),(1000,1000,7)]
    r = batch(snapshot,seg,20,xyz)
    expected = [point(snapshot,seg,20,p).mixture_kg_m3 for p in xyz]
    np.testing.assert_array_equal(r.mixture_kg_m3,expected)
    np.testing.assert_array_equal(r.mixture_kg_m3,batch(snapshot,seg,20,np.asarray(xyz)).mixture_kg_m3)
    assert not r.mixture_kg_m3.flags.writeable


@pytest.mark.parametrize('wind', [(5,0),(0,5),(3,4),(-3,-4)])
def test_signed_coordinates_against_independent_and_frozen(snapshot,wind):
    s = snapshot.model_copy(update={'wind_x_m_s':wind[0],'wind_y_m_s':wind[1]})
    xyz = [(25,-13,3),(-5,-27,3)]
    r = batch(s,released_segment_at(s,20,0),20,xyz)
    expected_x = [(wind[0]*(a-10)+wind[1]*(b+20))/5 for a,b,_ in xyz]
    expected_y = [(-wind[1]*(a-10)+wind[0]*(b+20))/5 for a,b,_ in xyz]
    np.testing.assert_array_equal(r.x_downwind_m,expected_x)
    np.testing.assert_array_equal(r.y_crosswind_m,expected_y)
    assert r.y_crosswind_m[0]*r.y_crosswind_m[1] < 0
    frozen_x,frozen_y,_ = transform_to_wind_coordinates([25,-5],[-13,-27],source_x_m=10,source_y_m=-20,wind_x_m_s=wind[0],wind_y_m_s=wind[1])
    np.testing.assert_array_equal(r.x_downwind_m,frozen_x)
    np.testing.assert_array_equal(r.y_crosswind_m,frozen_y)


@pytest.mark.parametrize('surface', ['open_country','urban'])
@pytest.mark.parametrize('stability', list('ABCDEF'))
@pytest.mark.parametrize('distance', [.1,2.5,67.5,1000,10000])
def test_briggs_exact_equivalence(surface,stability,distance):
    sx,sy,sz = dispersion_parameters(distance,surface,stability)
    expected_y,expected_z = sigma_y_z(distance,surface,stability)
    assert sx == sy == float(expected_y)
    assert sz == float(expected_z)


BAD = [float('nan'),float('inf'),float('-inf'),True,False,'1',None,[],{},np.bool_(True)]

@pytest.mark.parametrize('bad', BAD+[0,-1])
@pytest.mark.parametrize('field', ['mass_kg','age_s','duration_s'])
def test_invalid_segment_quantities_fail_closed(snapshot,field,bad):
    corrupt = replace(released_segment_at(snapshot,20,0),**{field:bad})
    with pytest.raises(SinglePuffError) as caught: point(snapshot,corrupt,20,(50.5,34,7))
    assert caught.value.issues[0].severity == 'error'


@pytest.mark.parametrize('bad', BAD)
@pytest.mark.parametrize('axis', [0,1,2])
def test_bad_coordinates(snapshot,bad,axis):
    xyz = [50.5,34,7]
    xyz[axis] = bad
    with pytest.raises(SinglePuffError): point(snapshot,released_segment_at(snapshot,20,0),20,xyz)


@pytest.mark.parametrize('bad', BAD+[-1,21])
def test_bad_query(snapshot,bad):
    with pytest.raises((SinglePuffError,TimeDiscretizationError)):
        prepare_single_puff(snapshot,released_segment_at(snapshot,20,0),bad)


@pytest.mark.parametrize('bad', BAD+[0,-1])
def test_bad_briggs_distance(bad):
    with pytest.raises(SinglePuffError): dispersion_parameters(bad,'urban','D')


@pytest.mark.parametrize('field,bad', [('segment_index',True),('segment_index',-1),('is_complete',1),('start_time_s',True),('effective_end_time_s',float('nan')),('representative_release_time_s',0)])
def test_other_segment_tampering(snapshot,field,bad):
    with pytest.raises((SinglePuffError,TimeDiscretizationError)):
        prepare_single_puff(snapshot,replace(released_segment_at(snapshot,20,0),**{field:bad}),20)


@pytest.mark.parametrize('xyz', [[],[(1,2)],[(1,2,-1)],np.array([[True,False,True]]),np.array([['1','2','3']]),np.array([[1,2,float('inf')]]),np.array([1,2,3]),np.array([[1,2,3]],dtype=object)])
def test_batch_shape_and_dtype(snapshot,xyz):
    with pytest.raises(SinglePuffError): batch(snapshot,released_segment_at(snapshot,20,0),20,xyz)


@pytest.mark.parametrize('field,bad', [('wind_x_m_s',True),('wind_y_m_s',float('inf')),('source_height_m',-1),('source_x_m',float('nan')),('release_rate_kg_s','2')])
def test_snapshot_tampering_revalidated(snapshot,field,bad):
    seg = released_segment_at(snapshot,20,0)
    object.__setattr__(snapshot,field,bad)
    with pytest.raises(ValidationError): prepare_single_puff(snapshot,seg,20)


def test_raw_dict_and_snapshot_equal(snapshot):
    seg = released_segment_at(snapshot,20,0)
    assert point(snapshot,seg,20,(50.5,34,7)) == point(snapshot.model_dump(),seg,20,(50.5,34,7))


def test_finite_extremes_derived_overflow_fail(snapshot):
    with pytest.raises(SinglePuffError) as caught:
        point(snapshot,released_segment_at(snapshot,20,0),20,(1e308,1e308,7))
    assert caught.value.issues[0].code == 'calculation_error'
    with pytest.raises(SinglePuffError): dispersion_parameters(1e308,'urban','A')


def test_no_frozen_kernel_call(monkeypatch,snapshot):
    import modules.module3_dispersion.kernel as steady
    def forbidden(*args,**kwargs): raise AssertionError('Dynamic must not call frozen kernel')
    monkeypatch.setattr(steady,'sigma_y_z',forbidden)
    monkeypatch.setattr(steady,'transform_to_wind_coordinates',forbidden)
    assert point(snapshot,released_segment_at(snapshot,20,0),20,(50.5,34,7)).mixture_kg_m3 > 0


def test_warnings_and_confirmation_retained(snapshot):
    p = prepare_single_puff(snapshot,released_segment_at(snapshot,20,0),20)
    assert 'light_gas_buoyancy_not_modeled' in [w.code for w in p.warnings]
    assert p.confirmed_warning_codes == snapshot.confirmed_warning_codes
    assert p.model_version == 'gaussian_puff_v0.1'


@pytest.mark.parametrize('field,value,code', [('mass_kg',0,'mass_balance_error'),('age_s',0,'puff_age_error'),('mass_kg',float('inf'),'mass_balance_error'),('age_s',float('nan'),'puff_age_error')])
def test_physical_failure_issue_codes(snapshot,field,value,code):
    with pytest.raises(SinglePuffError) as caught:
        prepare_single_puff(snapshot,replace(released_segment_at(snapshot,20,0),**{field:value}),20)
    assert caught.value.issues[0].code == code


def test_tiny_positive_age_not_floored(snapshot):
    seg = released_segment_at(snapshot,5.000001,0)
    assert seg.age_s == .0000005
    p = prepare_single_puff(snapshot,seg,5.000001)
    assert p.transport_distance_m == 5*.0000005
    assert p.sigma_x_m < 1e-6
    assert p.segment.mass_kg == .000002
    r = point(snapshot,seg,5.000001,(p.center_x_m,p.center_y_m,7))
    assert math.isfinite(r.mixture_kg_m3) and r.mixture_kg_m3 > 0


def test_low_wind_confirmation_and_no_snapshot_bypass(snapshot):
    raw = snapshot.model_dump()
    raw.update(wind_x_m_s=.3,wind_y_m_s=0)
    with pytest.raises(ValidationError):
        prepare_single_puff(raw,released_segment_at(snapshot,20,0),20)
    raw['confirmed_warning_codes'] = ['light_gas_buoyancy_not_modeled','low_wind_warning']
    s = GaussianPuffInputSnapshot.model_validate(raw)
    p = prepare_single_puff(s,released_segment_at(s,20,0),20)
    assert 'low_wind_warning' in [w.code for w in p.warnings]


@pytest.mark.parametrize('field,value', [('surface_category','rural'),('stability_class','G'),('surface_category',True),('stability_class',['D'])])
def test_dispersion_enums(field,value):
    args = dict(distance_m=10,surface_category='open_country',stability_class='D')
    args[field] = value
    with pytest.raises(SinglePuffError): dispersion_parameters(**args)


def test_malformed_segment_and_query_zero_stage(snapshot):
    seg = released_segment_at(snapshot,20,0)
    with pytest.raises(SinglePuffError): prepare_single_puff(snapshot,{},20)
    with pytest.raises(TimeDiscretizationError): prepare_single_puff(snapshot,seg,5)


def test_center_derived_overflow(snapshot):
    s = snapshot.model_copy(update={'wind_x_m_s':1e308,'wind_y_m_s':1e308})
    with pytest.raises(SinglePuffError): prepare_single_puff(s,released_segment_at(s,20,0),20)


def test_evaluation_order_and_input_arrays_unchanged(snapshot):
    seg = released_segment_at(snapshot,20,0)
    xyz = np.array([[50.5,34,7],[48,32,3],[52,39,11]],dtype=float)
    before = xyz.copy()
    forward = batch(snapshot,seg,20,xyz).mixture_kg_m3
    reverse = batch(snapshot,seg,20,xyz[::-1]).mixture_kg_m3
    np.testing.assert_array_equal(forward,reverse[::-1])
    np.testing.assert_array_equal(before,xyz)


def test_halfspace_numerical_mass_integral(snapshot):
    # Independently choose center, Briggs widths, domain, target mass and quadrature.
    seg = released_segment_at(snapshot,20,0)
    sy = .08*67.5/math.sqrt(1+.0001*67.5)
    sz = .06*67.5/math.sqrt(1+.0015*67.5)
    a = np.linspace(-6*sy,6*sy,81)
    z = np.linspace(0,7+6*sz,81)
    xx,yy = np.meshgrid(a,a,indexing='xy')
    coordinates = np.column_stack(((50.5+.6*xx-.8*yy).ravel(),(34+.8*xx+.6*yy).ravel(),np.zeros(xx.size)))
    integrals = []
    for height in z:
        coordinates[:,2] = height
        c = batch(snapshot,seg,20,coordinates).mixture_kg_m3.reshape(81,81)
        integrals.append(np.trapezoid(np.trapezoid(c,x=a,axis=1),x=a))
    actual = np.trapezoid(integrals,x=z)
    truncated = 6*math.erf(6/math.sqrt(2))**2*.5*(math.erf(6/math.sqrt(2))+math.erf((14/sz+6)/math.sqrt(2)))
    assert abs(actual-truncated)/6 < 1e-7
    assert abs(actual-6)/6 < 1e-7
