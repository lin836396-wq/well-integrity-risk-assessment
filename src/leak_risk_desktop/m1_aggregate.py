"""UI adapter v0.1: all business mutations go through M1 aggregate services."""
from contextlib import contextmanager
from pathlib import Path
import getpass
import hashlib
from threading import Lock
from modules.module1_basic_data.region_repository import RegionRepository, region_extension_available
from modules.module1_basic_data.region_service import RegionAggregateService
from modules.module1_basic_data.region_contracts import Calibration, StationInput
from modules.module1_basic_data.repositories import M1Error
from .m1_region import CONTROL_WELL_NAME, M1RegionManager, M1UiError, MapMetadata, RegionData
from .workspace import read_only

class AggregateRegionManager(M1RegionManager):
    def __init__(self,session):
        super().__init__(session); self.loaded={}; self.quality_origin=None
        self._new_region_owner=None
        self._loaded_data={}; self._last_create=None
        self._region_save_lock=Lock()
        self.last_region_save_disposition=None

    def begin_region(self):
        """Only an explicit new-form action starts a different save request."""
        self._new_region_owner=self.session.document.workspace_id if self.session.document else None
        self._last_create=None

    @property
    def region_save_active(self):
        return self._region_save_lock.locked()

    @contextmanager
    def _region_save_guard(self):
        if not self._region_save_lock.acquire(blocking=False):
            raise M1UiError('save_in_progress','区域','保存中…','请稍候。')
        self.last_region_save_disposition='saving'
        try:
            yield
        except Exception:
            self.last_region_save_disposition='failed'
            raise
        finally:
            self._region_save_lock.release()

    @staticmethod
    def _input_signature(value,quality_origin):
        image_sha256=hashlib.sha256(Path(value.image_path).read_bytes()).hexdigest()
        return (
            value.region_name,
            image_sha256,
            value.east_west_m,
            value.north_south_m,
            value.north_up,
            value.coordinate_type,
            value.control_pixel_u,
            value.control_pixel_v,
            value.control_longitude_deg,
            value.control_latitude_deg,
            CONTROL_WELL_NAME,
            quality_origin,
        )

    @staticmethod
    def _aggregate_signature(aggregate):
        c=aggregate.calibration
        control=next(
            member.payload()
            for member in aggregate.members
            if member.ref.record_id==aggregate.control_well_id
        )
        return (
            c.region_name,
            aggregate.asset_sha256,
            c.east_west_m,
            c.north_south_m,
            c.north_up,
            c.coordinate_type,
            c.control_pixel_u,
            c.control_pixel_v,
            c.control_longitude_deg,
            c.control_latitude_deg,
            control['well_name'],
            c.quality_origin,
        )

    @contextmanager
    def _aggregate_service(self,*,write=False):
        doc=self.session.document
        if doc is None or self.session.path is None or self.session.saved is None:
            raise M1UiError('workspace_unsaved','项目','请先保存当前项目','在工作台保存项目后重试。')
        if write and (read_only(self.session.path) or self.session.document!=self.session.saved):
            raise M1UiError('workspace_not_writable','项目','项目只读或有未保存修改','先保存项目或选择可写项目。')
        if write:
            if doc.m1_database and not Path(doc.m1_database).is_file():
                raise M1UiError('data_missing','基础资料','当前项目资料文件缺失','恢复原资料，不自动新建同名资料。')
            database,assets=self.ensure_storage()
        else:
            if not doc.m1_database or not doc.asset_root:
                yield None; return
            database,assets=Path(doc.m1_database),Path(doc.asset_root)
            if not database.is_file(): raise M1UiError('data_missing','基础资料','当前项目资料缺失','恢复原资料。')
            # An ordinary legacy DB without the extension has no aggregate regions.
            if not region_extension_available(database):
                yield None; return
        repo=None
        try:
            repo=RegionRepository(database,readonly=not write)
            yield RegionAggregateService(repo,asset_root=assets,owner_project_id=doc.workspace_id)
        except M1Error as e:
            if e.code=='save_status_unconfirmed':
                raise M1UiError(e.code,'区域','保存状态待确认，请保留当前资料并核查。','请重新打开当前区域核实，不要重复新建。') from e
            raise M1UiError(e.code,e.field,str(e),'核对当前区域版本、资料状态和保存位置；不要自动审核或发布。') from e
        finally:
            if repo is not None: repo.close()

    def _find(self,service,ref):
        if service is None: raise M1UiError('region_missing','区域','区域不存在','选择已保存区域。')
        for a in service.list_regions():
            if a.members[2].ref.record_id==ref.record_id:
                return service.get(a.aggregate_id,ref.version)
        raise M1UiError('region_missing','区域','区域不属于当前项目','重新选择当前项目区域。')

    def _data(self,s,a):
        c=a.calibration
        control=next(r.payload() for r in a.members if r.ref.record_id==a.control_well_id)
        m=MapMetadata(asset_relative_path=a.asset_path,asset_sha256=a.asset_sha256,image_format=a.image_format.lower(),pixel_width=a.pixel_width,pixel_height=a.pixel_height,
            east_west_m=c.east_west_m,north_south_m=c.north_south_m,north_up=c.north_up,coordinate_type=c.coordinate_type,
            control_pixel_u=c.control_pixel_u,control_pixel_v=c.control_pixel_v,control_x_m=control['x_m'],control_y_m=control['y_m'],
            control_longitude_deg=c.control_longitude_deg,control_latitude_deg=c.control_latitude_deg,control_well_id=a.control_well_id)
        key=(s.owner,a.members[2].ref)
        self.loaded[key]=a
        result=RegionData(a.members[2],a.members[1],a.members[0],m,s._asset(a))
        self._loaded_data[key]=result
        return result

    def list_regions(self):
        with self._aggregate_service() as s:
            return () if s is None else tuple((a.members[2].ref,a.calibration.region_name,a.state) for a in s.list_regions())

    def get_region(self,ref):
        with self._aggregate_service() as s: return self._data(s,self._find(s,ref))

    def create_region(self,value):
        if self.quality_origin is None: raise M1UiError('source_required','资料来源','请选择实际采集或开发演示来源','保存不会提升来源质量。')
        with self._region_save_guard():
            owner=self.session.document.workspace_id if self.session.document else None
            signature=self._input_signature(value,self.quality_origin)
            if self._last_create and self._last_create[:2]==(owner,signature):
                cached_data=self._last_create[2]
                cached_aggregate=self.loaded.get((owner,cached_data.project.ref))
                if cached_aggregate is not None and cached_aggregate.state=='draft':
                    self.last_region_save_disposition='no_change'
                    return cached_data
            c=Calibration(**value.model_dump(exclude={'image_path'}),quality_origin=self.quality_origin)
            with self._aggregate_service(write=True) as s:
                payload=dict(calibration=c.model_dump(),image_sha256=signature[1],actor=getpass.getuser())
                request_id=s.prepare_save_request('create_region',payload,new_request=self._new_region_owner==s.owner)
                self._new_region_owner=None
                result=self._data(s,s.create(c,value.image_path,actor=getpass.getuser(),request_id=request_id))
                self._last_create=(owner,signature,result)
                self.last_region_save_disposition='saved'
                return result

    def update_region(self,ref,value):
        with self._region_save_guard():
            owner=self.session.document.workspace_id if self.session.document else None
            key=(owner,ref); cached=self.loaded.get(key)
            if cached is not None and cached.state=='draft' and self._input_signature(value,cached.calibration.quality_origin)==self._aggregate_signature(cached):
                result=self._loaded_data.get(key)
                if result is not None:
                    self.last_region_save_disposition='no_change'
                    return result
            with self._aggregate_service(write=True) as s:
                a=self._find(s,ref); expected=self.loaded.get((s.owner,ref),a)
                signature=self._input_signature(value,a.calibration.quality_origin)
                if a.state=='draft' and signature==self._aggregate_signature(a):
                    self.last_region_save_disposition='no_change'
                    return self._data(s,a)
                c=Calibration(**value.model_dump(exclude={'image_path'}),quality_origin=a.calibration.quality_origin)
                payload=dict(calibration=c.model_dump(),image_sha256=signature[1],actor=getpass.getuser())
                request_id=s.prepare_save_request(f'update_region:{a.aggregate_id}:{a.version}',payload)
                committed=s.recover_save(request_id)
                if committed is not None:
                    self.last_region_save_disposition='saved'
                    return self._data(s,committed)
                result=self._data(s,s.update(a.aggregate_id,a.version,c,value.image_path,actor=getpass.getuser(),expected_etag=expected.etag,request_id=request_id))
                self.last_region_save_disposition='saved'
                return result

    def list_wells(self,project_id):
        with self._aggregate_service() as s:
            if s is None: return ()
            a=next((a for a in s.list_regions() if a.members[2].ref.record_id==project_id),None)
            if a is None: return ()
            a=s.get(a.aggregate_id,a.version)
            return tuple(r for r in a.members if r.ref.kind=='well_record')

    def _station(self,value):
        if value.ground_elevation_m is not None: raise M1UiError('vertical_datum_missing','地面高程','本轮区域未建立高程基准，不能录入地面高程','后续提供明确高程基准后再接入。')
        return StationInput(**value.model_dump(exclude={'ground_elevation_m'}))

    def add_well(self,ref,value):
        with self._aggregate_service(write=True) as s:
            a=self._find(s,ref); expected=self.loaded.get((s.owner,ref),a)
            new=s.save_station(a.aggregate_id,a.version,self._station(value),actor=getpass.getuser(),expected_etag=expected.etag)
            self._data(s,new); return new.members[-1]

    def _well_region(self,s,ref):
        for a in s.list_regions():
            if a.version==ref.version and any(r.ref==ref for r in a.members): return s.get(a.aggregate_id,a.version)
        raise M1UiError('identity_mismatch','井站','井站不属于当前项目或版本','重新选择井站。')

    def update_well(self,ref,value):
        with self._aggregate_service(write=True) as s:
            a=self._well_region(s,ref); expected=self.loaded.get((s.owner,a.members[2].ref),a)
            new=s.save_station(a.aggregate_id,a.version,self._station(value),actor=getpass.getuser(),expected_etag=expected.etag,well_id=ref.record_id)
            self._data(s,new); return next(r for r in new.members if r.ref==ref)

    def delete_well(self,ref):
        with self._aggregate_service(write=True) as s:
            a=self._well_region(s,ref); expected=self.loaded.get((s.owner,a.members[2].ref),a)
            new=s.delete_station(a.aggregate_id,a.version,ref.record_id,actor=getpass.getuser(),expected_etag=expected.etag)
            self._data(s,new)

    def validate_region(self,ref):
        with self._aggregate_service(write=True) as s:
            a=self._find(s,ref); expected=self.loaded.get((s.owner,ref),a)
            validated=s.validate(a.aggregate_id,a.version,actor=getpass.getuser(),expected_etag=expected.etag)
            self.loaded[(s.owner,ref)]=validated; self._last_create=None
            return validated

    def revise_region(self,ref):
        with self._aggregate_service(write=True) as s:
            a=self._find(s,ref)
            return self._data(s,s.revise(a.aggregate_id,a.version,actor=getpass.getuser()))
