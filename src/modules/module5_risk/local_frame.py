"""Explicit identity-only adapter for the two existing local CRS serializers."""
import json

def same_frame(a,b):
    if a==b:return True
    try:a=json.loads(a);b=json.loads(b)
    except (TypeError,ValueError):return False
    if not isinstance(a,dict) or not isinstance(b,dict):return False
    required=('coordinate_system_id','origin_description','length_unit','x_axis_direction','y_axis_direction')
    if any(not a.get(k) or a.get(k)!=b.get(k) for k in required):return False
    if a['length_unit']!='m' or a['x_axis_direction']!='east' or a['y_axis_direction']!='north':return False
    defaults={'epsg_code':None,'north_azimuth_deg':0.,'crs_type':'local_cartesian','transform_method':'north_up_image_linear_scale','transform_version':'v0.1','version':'1'}
    if any(a.get(k,v)!=b.get(k,v) for k,v in defaults.items()):return False
    # Names are descriptive; unknown metadata is not silently ignored.
    known=set(required)|set(defaults)|{'coordinate_system_name'}
    return all(a.get(k)==b.get(k) for k in (set(a)|set(b))-known)
