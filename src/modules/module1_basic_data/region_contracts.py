"""Region aggregate extension v0.1; not a replacement for frozen M1 records.

Pixels refer to the original raster, metres to its north-up local plane.
No single-point geographic projection or survey accuracy is inferred.
"""
from typing import Literal
from pydantic import Field, model_validator, StrictBool
from .contracts import Contract, Text, Real, Version, Origin, RecordVersion, RecordRef, Hash

class Calibration(Contract):
    region_name: Text
    east_west_m: Real = Field(gt=0)
    north_south_m: Real = Field(gt=0)
    north_up: StrictBool
    coordinate_type: Literal['CGCS2000','WGS84','GCJ-02','other_uncertain']
    control_pixel_u: Real = Field(ge=0)
    control_pixel_v: Real = Field(ge=0)
    control_longitude_deg: Real = Field(ge=-180,le=180)
    control_latitude_deg: Real = Field(ge=-90,le=90)
    quality_origin: Origin
    @model_validator(mode='after')
    def north(self):
        if not self.north_up: raise ValueError('目前仅支持已确认正北朝上的图片')
        return self

class StationInput(Contract):
    well_name: Text
    x_m: Real = Field(ge=0)
    y_m: Real = Field(ge=0)
    longitude_deg: Real | None = Field(default=None,ge=-180,le=180)
    latitude_deg: Real | None = Field(default=None,ge=-90,le=90)
    location_accuracy_m: Real | None = Field(default=None,ge=0)
    surface_category_default: Literal['open_country','urban'] | None = None
    @model_validator(mode='after')
    def pair(self):
        if (self.longitude_deg is None)!=(self.latitude_deg is None): raise ValueError('经纬度必须成对填写')
        return self

class RegionAggregate(Contract):
    schema_version: Literal['m1_region_aggregate_v0.1']='m1_region_aggregate_v0.1'
    aggregate_id: Text
    version: Version
    owner_project_id: Text
    state: Literal['draft','validated','approved','published','superseded','withdrawn']
    etag: Version
    creator: Text
    calibration: Calibration
    asset_id: Text
    asset_path: Text
    asset_sha256: Hash
    pixel_width: Version
    pixel_height: Version
    image_format: Text
    control_well_id: Text
    members: tuple[RecordVersion,...]
    evidence_ref: RecordRef | None = None
    reviewed_by: Text | None = None
    reviewed_at: Text | None = None
    qualification_statement: Text | None = None
    published_by: Text | None = None

    @model_validator(mode='after')
    def structure(self):
        from .contracts import MODELS, digest, IDS
        refs={r.ref for r in self.members}
        if tuple(r.ref.kind for r in self.members[:3])!=('source_record','coordinate_system','project_record'):
            raise ValueError('内部对象必须按来源、坐标、区域、井站排序')
        if len(refs)!=len(self.members): raise ValueError('重复对象')
        if any(r.ref.version!=self.version for r in self.members): raise ValueError('聚合版本不一致')
        for kind in ('source_record','coordinate_system','project_record'):
            if sum(r.ref.kind==kind for r in self.members)!=1: raise ValueError('区域、坐标和地图来源必须各有一项')
        by_kind={r.ref.kind:r for r in self.members}
        s,c,p=(by_kind[k] for k in ('source_record','coordinate_system','project_record'))
        ids={s.ref.record_id}; names=[]; controls=[]
        for r in self.members:
            MODELS[r.ref.kind].model_validate(r.payload())
            if digest(r.payload())!=r.content_sha256 or r.payload()[IDS[r.ref.kind]]!=r.ref.record_id:
                raise ValueError('内部对象内容指纹或稳定标识不一致')
            if r.lifecycle_status!='draft' or r.quality_status!='not_judged' or r.approved_by is not None:
                raise ValueError('聚合暂存成员不得自述正式或审核资格')
            expected=() if r is s else (s.ref,) if r is c else (s.ref,c.ref) if r is p else (s.ref,c.ref,p.ref)
            if set(r.selected_record_versions)!=set(expected): raise ValueError('只能引用同一区域内规定的精确对象')
            if r.ref.kind=='well_record':
                w=r.payload(); names.append(w['well_name'])
                if w['project_id']!=p.ref.record_id or w['coordinate_system_id']!=c.ref.record_id or w['coordinate_system_version']!=str(self.version): raise ValueError('井站区域/坐标归属错误')
                if set(w['source_record_ids'])!=ids: raise ValueError('井站来源错误')
                if not 0<=w['x_m']<=self.calibration.east_west_m or not 0<=w['y_m']<=self.calibration.north_south_m: raise ValueError('井站超出图片范围')
                if r.ref.record_id==self.control_well_id: controls.append(w)
            elif r.ref.kind not in ('source_record','coordinate_system','project_record'): raise ValueError('聚合不支持该对象')
        if len(set(names))!=len(names) or len(controls)!=1: raise ValueError('井站名称重复或定位基准井站缺失')
        k=self.calibration
        if k.control_pixel_u>self.pixel_width or k.control_pixel_v>self.pixel_height: raise ValueError('基准点超出原图')
        w=controls[0]
        if (w['x_m'],w['y_m'],w['longitude_deg'],w['latitude_deg'])!=(k.control_pixel_u/self.pixel_width*k.east_west_m,(self.pixel_height-k.control_pixel_v)/self.pixel_height*k.north_south_m,k.control_longitude_deg,k.control_latitude_deg): raise ValueError('基准井站与标定不一致')
        if p.payload()['primary_coordinate_system_id']!=c.ref.record_id or set(p.payload()['source_record_ids'])!=ids: raise ValueError('区域绑定不一致')
        cp=c.payload()
        if (cp['crs_type'],cp['length_unit'],cp['x_axis_direction'],cp['y_axis_direction'],cp['north_azimuth_deg'])!=('local_cartesian','m','east','north',0.0): raise ValueError('局部平面轴向不一致')
        src=s.payload()
        if src['file_asset_id']!=self.asset_id or src['sha256']!=self.asset_sha256 or src['quality_origin']!=k.quality_origin: raise ValueError('地图来源绑定不一致')
        if self.state in ('approved','published','superseded','withdrawn') and any(x is None for x in (self.evidence_ref,self.reviewed_by,self.reviewed_at,self.qualification_statement)): raise ValueError('审核链缺失')
        return self
