"""Phase-1 GIS presentation checks; no solver or frozen M6 mutation."""
from types import SimpleNamespace

import pytest

from leak_risk_desktop.m6_spatial import (
    CoordinateFrame, crs_signature, frame_from_binding, nearest_sample,
    require_compatible_crs, result_layer, wind_vector,
)


VIEW_CRS={
    'coordinate_system_id':'LOCAL-1','length_unit':'m',
    'x_axis_direction':'east','y_axis_direction':'north','epsg_code':None,
}
REGION_CRS={
    **VIEW_CRS,'crs_type':'local_cartesian','transform_method':'north_up_image_linear_scale',
}


def test_coordinate_frame_roundtrip_and_exact_extent():
    binding=dict(pixel_width=2000,pixel_height=1000,xmin=0.,xmax=1000.,ymin=0.,ymax=500.)
    frame=frame_from_binding(binding,view_crs=VIEW_CRS,region_crs=REGION_CRS)
    assert frame.extent==(0.,1000.,0.,500.)
    assert frame.local_to_pixel(500.,250.)==(1000.,500.)
    assert frame.pixel_to_local(1000.,500.)==(500.,250.)
    assert frame.raster_extent==(0.,2000.,0.,1000.)
    assert frame.local_to_display(500.,250.)==(1000.,500.)
    assert frame.display_to_local(1000.,500.)==(500.,250.)


def test_mismatched_raster_and_local_ratios_keep_reversible_binding():
    frame=CoordinateFrame(1856,839,0.,2440.,0.,1250.)
    assert frame.local_to_display(0.,0.)==(0.,0.)
    assert frame.local_to_display(2440.,1250.)==(1856.,839.)
    assert frame.display_to_local(928.,419.5)==pytest.approx((1220.,625.))


def test_coordinate_binding_fails_closed_without_inference():
    assert crs_signature(VIEW_CRS)==('LOCAL-1','m','east','north',None)
    with pytest.raises(ValueError,match='标识不一致'):
        require_compatible_crs(VIEW_CRS,{**REGION_CRS,'coordinate_system_id':'OTHER'})
    with pytest.raises(ValueError,match='米制局部平面'):
        require_compatible_crs({**VIEW_CRS,'length_unit':'ft'},REGION_CRS)
    with pytest.raises(ValueError,match='结构化定义'):
        require_compatible_crs('unregistered-local-grid',REGION_CRS)
    with pytest.raises(ValueError,match='缺少字段'):
        frame_from_binding(dict(pixel_width=10,pixel_height=10),view_crs=VIEW_CRS,region_crs=REGION_CRS)


def test_wind_query_and_layer_labels_preserve_source_values():
    assert wind_vector({'wind_x_m_s':3.,'wind_y_m_s':4.})==(3.,4.,5.)
    assert wind_vector({'wind_x_m_s':0.,'wind_y_m_s':0.}) is None
    rows=(SimpleNamespace(point_id='A',x_m=0.,y_m=0.,value=None,status='unknown'),
          SimpleNamespace(point_id='B',x_m=10.,y_m=0.,value=2.5,status='computed'))
    point,distance=nearest_sample(rows,8.,0.)
    assert point.point_id=='B' and point.value==2.5 and distance==2.
    assert result_layer('D31','H2S_concentration')[0]=='H₂S浓度采样'
    assert result_layer('D4','vce')[0]=='爆炸超压采样'


def test_coordinate_frame_rejects_invalid_geometry():
    with pytest.raises(ValueError):CoordinateFrame(0,100,0.,1.,0.,1.)
    with pytest.raises(ValueError):CoordinateFrame(100,100,1.,1.,0.,1.)
