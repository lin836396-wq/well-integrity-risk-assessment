"""Atomic region aggregate service v0.1. No solver, UI or publication shortcut."""
from pathlib import Path
from uuid import uuid4
from contextlib import contextmanager
import hashlib
import io
import os
import logging
from PIL import Image
from .contracts import RecordRef, RecordVersion, SourceRecord, canonical, digest, parse_json
from .services import Module1Service, now, text
from .repositories import M1Error
from .region_repository import RegionRepository
from .region_contracts import Calibration, StationInput, RegionAggregate
from .importers import safe_path

LOG=logging.getLogger(__name__)

class _JoinedTransaction:
    """Private adapter: existing services join the aggregate's active transaction.

    All guards/audit/approval logic stays in the frozen repository and service.
    Never exposed as an ordinary service or used outside an active transaction.
    """
    def __init__(self,repo): self.repo=repo
    def __getattr__(self,name): return getattr(self.repo,name)
    @contextmanager
    def transaction(self):
        if not self.repo._depth: raise M1Error('transaction_required','region','聚合事务未开启')
        yield self.repo

class RegionAggregateService:
    def __init__(self,repository: RegionRepository,*,asset_root: str | Path,owner_project_id: str):
        self.repository=repository; self.asset_root=Path(asset_root).resolve(); self.owner=text(owner_project_id)
        self.base=Module1Service(repository,asset_root=self.asset_root)

    def get(self,aid: str,version: int) -> RegionAggregate:
        a=self.repository.aggregate(self.owner,aid,version); self._asset(a); return a

    def list_regions(self) -> tuple[RegionAggregate,...]:
        return self.repository.list_aggregates(self.owner)

    def _asset(self,a):
        path=safe_path(self.asset_root,a.asset_path)
        try: raw=path.read_bytes()
        except OSError as e: raise M1Error('asset_missing','地图底图','底图缺失或不可读取') from e
        if hashlib.sha256(raw).hexdigest()!=a.asset_sha256: raise M1Error('artifact_integrity_error','地图底图','底图内容已改变')
        name,size,h=self.repository.get_asset(a.asset_id)
        if (name,size,h)!=(a.asset_path,len(raw),a.asset_sha256): raise M1Error('artifact_integrity_error','地图底图','资产登记不一致')
        return path

    @staticmethod
    def _image(path):
        path=Path(path)
        if path.suffix.lower() not in ('.png','.jpg','.jpeg','.bmp','.tif','.tiff'): raise M1Error('image_format','地图底图','不支持该图片格式')
        try:
            raw=path.read_bytes()
            with Image.open(io.BytesIO(raw)) as image:
                image.load(); width,height=image.size; fmt=image.format
                if fmt not in ('PNG','JPEG','BMP','TIFF'): raise ValueError('unsupported decoder')
        except (OSError,ValueError) as e: raise M1Error('image_invalid','地图底图','原图不存在、损坏或无法解码') from e
        return raw,width,height,fmt

    def _members(self,c,asset_id,h,width,height,actor,*,version=1,old=None):
        base=self.base
        prior={r.ref.kind:r for r in old.members} if old else {}
        def draft(kind,p,deps,previous=None):
            previous=previous or prior.get(kind)
            return base._draft(kind,p,actor,'区域聚合草稿',deps,rid=previous.ref.record_id if previous else None,version=version,supersedes=previous.ref.version if previous and previous.ref.version<version else previous.supersedes_version if previous else None)
        s=draft('source_record',dict(source_type='map',title=c.region_name+'底图',locator='受控原始截图；单点标定非测绘成果',file_asset_id=asset_id,sha256=h,approval_status='draft',quality_origin=c.quality_origin,notes=canonical(c)),())
        coord=draft('coordinate_system',dict(coordinate_system_name=c.region_name+'局部平面',crs_type='local_cartesian',length_unit='m',origin_description='原图左下角；基准经纬度仅追溯，不推导原点经纬度',x_axis_direction='east',y_axis_direction='north',north_azimuth_deg=0.0,transform_method='north_up_image_linear_scale',transform_version='v0.1'),(s.ref,))
        p=draft('project_record',dict(project_name=c.region_name,primary_coordinate_system_id=coord.ref.record_id,source_record_ids=(s.ref.record_id,)),(s.ref,coord.ref))
        wells=[]
        items=[r for r in old.members if r.ref.kind=='well_record'] if old else [None]
        for w in items:
            control=w is None or w.ref.record_id==old.control_well_id
            if control:
                data=dict(well_name=w.payload()['well_name'] if w else '定位基准井站',x_m=c.control_pixel_u/width*c.east_west_m,y_m=(height-c.control_pixel_v)/height*c.north_south_m,longitude_deg=c.control_longitude_deg,latitude_deg=c.control_latitude_deg)
                if w:
                    data.update(location_accuracy_m=w.payload().get('location_accuracy_m'),surface_category_default=w.payload().get('surface_category_default'))
            else: data=w.payload()
            data.update(project_id=p.ref.record_id,coordinate_system_id=coord.ref.record_id,coordinate_system_version=str(version),source_record_ids=(s.ref.record_id,))
            # Explicit previous prevents the generic by-kind lookup selecting a different well.
            if w: r=base._draft('well_record',data,actor,'区域井站资料', (s.ref,coord.ref,p.ref),rid=w.ref.record_id,version=version,supersedes=w.ref.version if w.ref.version<version else w.supersedes_version)
            else: r=base._draft('well_record',data,actor,'定位基准井站',(s.ref,coord.ref,p.ref),version=version)
            wells.append(r)
        return (s,coord,p,*wells)

    def recover_save(self,request_id: str,*,request_sha256: str | None=None) -> RegionAggregate | None:
        """Confirm a committed operation from records, edges and original image.

        The operation id alone is not authority: project, request and result
        bindings are checked. An unconfirmed operation must not be resubmitted
        under a new id. No orphan image is ever adopted.
        """
        text(request_id)
        row=self.repository.save_operation(request_id)
        if row is None: return None
        owner,request_hash,document,result_hash=row
        if owner!=self.owner: raise M1Error('save_request_project_mismatch','区域','保存请求不属于当前项目')
        if request_sha256 is not None and request_hash!=request_sha256:
            raise M1Error('save_request_conflict','区域','同一保存请求的输入已改变')
        a=RegionAggregate.model_validate(parse_json(document))
        if a.owner_project_id!=owner or digest(a)!=result_hash:
            raise M1Error('save_status_unconfirmed','区域','保存状态待确认，请保留当前资料并核查')
        current=self.get(a.aggregate_id,a.version)
        if current!=a:
            raise M1Error('save_result_changed','区域','原保存已完成，但资料已后续修改；请重新打开')
        self._cleanup_committed(a)
        return current

    def prepare_save_request(self,slot: str,payload: dict,*,new_request: bool=False) -> str:
        """Durable UI retry identity; explicit new form may start a new request."""
        text(slot)
        if type(new_request) is not bool: raise ValueError('new_request must be bool')
        with self.repository.transaction():
            prior=self.repository.db.execute('SELECT request_id FROM region_save_intents WHERE owner=? AND slot=?',(self.owner,slot)).fetchone()
            if prior:
                committed=self.repository.save_operation(prior[0])
                if committed:
                    saved=RegionAggregate.model_validate(parse_json(committed[2]))
                    if committed[0]!=self.owner or digest(saved)!=committed[3]:
                        raise M1Error('save_status_unconfirmed','区域','上次保存状态待确认')
                    self.get(saved.aggregate_id,saved.version)
            return self.repository.reserve_save_request(self.owner,slot,digest(payload),new_request=new_request)

    def _cleanup_committed(self,a):
        """Post-commit housekeeping cannot undo or misreport the commit."""
        final=safe_path(self.asset_root,a.asset_path)
        for suffix in ('.part','.pending'):
            path=final.with_suffix(final.suffix+suffix)
            try:
                if path.exists(): path.unlink()
            except OSError:
                LOG.warning('Committed region %s/%s: cleanup deferred for %s',a.aggregate_id,a.version,path,exc_info=True)

    def _save_image_aggregate(self,c,image_path,actor,old=None,*,request_id=None,expected_etag=None):
        c=Calibration.model_validate(c); text(actor)
        request_id=uuid4().hex if request_id is None else text(request_id)
        raw,w,h,fmt=self._image(image_path)
        if c.control_pixel_u>w or c.control_pixel_v>h: raise M1Error('point_outside_image','定位基准井站','点位必须在原始图像范围内')
        aid=uuid4().hex; checksum=hashlib.sha256(raw).hexdigest()
        request_hash=digest(dict(owner=self.owner,calibration=c.model_dump(),image_sha256=checksum,actor=actor,
            target=(old.aggregate_id,old.version,expected_etag) if old else None))
        relative='region_maps/'+aid+Path(image_path).suffix.lower()
        final=safe_path(self.asset_root,relative); final.parent.mkdir(parents=True,exist_ok=True)
        stage=final.with_suffix(final.suffix+'.part'); receipt=final.with_suffix(final.suffix+'.pending')
        members=self._members(c,aid,checksum,w,h,actor,version=old.version if old else 1,old=old)
        a=RegionAggregate(aggregate_id=old.aggregate_id if old else uuid4().hex,version=old.version if old else 1,
            owner_project_id=self.owner,state='draft',etag=old.etag+1 if old else 1,creator=old.creator if old else actor,
            calibration=c,asset_id=aid,asset_path=relative,asset_sha256=checksum,pixel_width=w,pixel_height=h,image_format=fmt,
            control_well_id=old.control_well_id if old else members[3].ref.record_id,members=members)
        try:
            with self.repository.transaction():
                previous=self.recover_save(request_id,request_sha256=request_hash)
                if previous is not None: return previous
                if old:
                    self._editable(old,expected_etag)
                    if self.get(old.aggregate_id,old.version)!=old or old.state!='draft': raise M1Error('lifecycle_error','区域','仅可编辑当前草稿')
                with receipt.open('x',encoding='utf8') as f:
                    f.write(canonical(dict(request_id=request_id,owner=self.owner,request_sha256=request_hash,
                        aggregate_id=a.aggregate_id,version=a.version,asset_id=aid,relative_path=relative,sha256=checksum)))
                    f.flush(); os.fsync(f.fileno())
                with stage.open('xb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
                if stage.read_bytes()!=raw: raise M1Error('asset_write_error','地图底图','暂存校验失败')
                os.rename(stage,final)
                self.repository.put_asset(aid,relative,len(raw),checksum)
                self.repository._store_aggregate(a,old)
                self._asset(a)
                self.repository._store_save_operation(request_id,request_hash,a)
            # Formal commit point: the repository transaction's COMMIT returned.
        except BaseException as error:
            # A COMMIT may have succeeded even if acknowledgement failed. A fresh
            # read-only connection is authoritative, never a local boolean.
            try:
                if self.repository.db.in_transaction:
                    raise RuntimeError('transaction outcome is still pending')
                repo=RegionRepository(self.repository.path,readonly=True)
                try:
                    observer=RegionAggregateService(repo,asset_root=self.asset_root,owner_project_id=self.owner)
                    previous=observer.recover_save(request_id,request_sha256=request_hash)
                finally: repo.close()
            except Exception as verification_error:
                LOG.error('Save %s outcome requires verification',request_id,exc_info=True)
                raise M1Error('save_status_unconfirmed','区域','保存状态待确认，请保留当前资料并核查；不要重复新建') from verification_error
            if previous is not None: return previous
            # Confirmed rollback. Only this invocation's unique paths are removed.
            cleanup_errors=[]
            for candidate in (stage,final):
                try:
                    if candidate.exists(): candidate.unlink()
                except OSError as e: cleanup_errors.append(str(e))
            if cleanup_errors:
                raise M1Error('asset_recovery_required','地图底图',f'事务未完成资产清理；保留恢复登记 {receipt.name}，不得认领为正式地图：{cleanup_errors}')
            if receipt.exists(): receipt.unlink()
            raise error
        try:
            return self.recover_save(request_id,request_sha256=request_hash)
        except Exception as error:
            LOG.error('Committed save %s failed read-back verification',request_id,exc_info=True)
            raise M1Error('save_status_unconfirmed','区域','保存状态待确认，请保留当前资料并核查；不要重复新建') from error

    def create(self,calibration: Calibration,image_path: str | Path,*,actor: str,request_id: str | None=None) -> RegionAggregate:
        """Retain request_id for retries; omission preserves legacy new-save behavior."""
        return self._save_image_aggregate(calibration,image_path,actor,request_id=request_id)

    def update(self,aid,version,calibration,image_path,*,actor,expected_etag,request_id=None):
        old=self.get(aid,version)
        return self._save_image_aggregate(calibration,image_path,actor,old,request_id=request_id,expected_etag=expected_etag)

    @staticmethod
    def _editable(a,expected):
        if a.state!='draft': raise M1Error('lifecycle_error','区域','仅草稿可编辑；已校验/审核/发布资料须新建修订版本')
        if type(expected) is not int or expected!=a.etag: raise M1Error('version_conflict','区域','资料已变化，请重新读取')

    def save_station(self,aid,version,value: StationInput,*,actor,expected_etag,well_id=None):
        value=StationInput.model_validate(value); text(actor)
        with self.repository.transaction():
            a=self.get(aid,version); self._editable(a,expected_etag)
            old=next((r for r in a.members if r.ref.record_id==well_id and r.ref.kind=='well_record'),None)
            if well_id is not None and old is None: raise M1Error('identity_mismatch','井站','井站不属于当前区域版本')
            s,c,p=a.members[:3]; data=value.model_dump()
            data.update(project_id=p.ref.record_id,coordinate_system_id=c.ref.record_id,coordinate_system_version=str(version),source_record_ids=(s.ref.record_id,))
            r=self.base._draft('well_record',data,actor,'新增或移动井站',(s.ref,c.ref,p.ref),rid=well_id,version=version,supersedes=old.supersedes_version if old else None)
            members=tuple(r if x.ref.record_id==well_id else x for x in a.members) if old else (*a.members,r)
            cal=a.calibration
            if well_id==a.control_well_id:
                if value.longitude_deg is None: raise M1Error('input_contract_error','定位基准井站','定位基准井站必须保留经纬度')
                cal=cal.model_copy(update=dict(control_pixel_u=value.x_m/cal.east_west_m*a.pixel_width,control_pixel_v=a.pixel_height-value.y_m/cal.north_south_m*a.pixel_height,control_longitude_deg=value.longitude_deg,control_latitude_deg=value.latitude_deg))
                # Store exactly the canonical forward conversion (same original pixel basis).
                data.update(x_m=cal.control_pixel_u/a.pixel_width*cal.east_west_m,y_m=(a.pixel_height-cal.control_pixel_v)/a.pixel_height*cal.north_south_m)
                r=self.base._draft('well_record',data,actor,'移动定位基准井站',(s.ref,c.ref,p.ref),rid=well_id,version=version,supersedes=old.supersedes_version)
                members=tuple(r if x.ref.record_id==well_id else x for x in members)
                src=s.payload(); src['notes']=canonical(cal)
                ss=s.model_copy(update=dict(payload_json=canonical(src),content_sha256=digest(src)))
                members=(ss,*members[1:])
            new=a.model_copy(update=dict(members=members,calibration=cal,etag=a.etag+1))
            self.repository._store_aggregate(new,a)
        return self.get(aid,version)

    def delete_station(self,aid,version,well_id,*,expected_etag,actor):
        text(actor)
        with self.repository.transaction():
            a=self.get(aid,version); self._editable(a,expected_etag)
            r=next((r for r in a.members if r.ref.kind=='well_record' and r.ref.record_id==well_id),None)
            if r is None or well_id==a.control_well_id: raise M1Error('protected_record','井站','定位基准井站不可删除，或所选井站不存在')
            # Any published predecessor or downstream reference conservatively protects deletion.
            if self.repository.db.execute("SELECT 1 FROM records WHERE kind='well_record' AND id=?",(well_id,)).fetchone(): raise M1Error('protected_record','井站','已进入历史版本链的井站不能删除')
            new=a.model_copy(update=dict(members=tuple(x for x in a.members if x!=r),etag=a.etag+1))
            self.repository._store_aggregate(new,a)
        return new

    def validate(self,aid,version,*,actor,expected_etag):
        text(actor)
        with self.repository.transaction():
            a=self.get(aid,version); self._editable(a,expected_etag)
            # Typed aggregate validation and asset verification occur on every get.
            new=a.model_copy(update=dict(state='validated',etag=a.etag+1))
            self.repository._store_aggregate(new,a,transition=True)
        return new

    def _evidence(self,ref):
        ref=RecordRef.model_validate(ref)
        if ref.kind!='source_record': raise M1Error('source_unapproved','审核依据','需要精确来源版本')
        r=self.repository.get(ref)
        from .publication import verify_record_approval
        verify_record_approval(self.repository,r)
        report=self.base.validate_record(ref)
        if r.lifecycle_status!='published' or report.errors: raise M1Error('source_unapproved','审核依据','来源未批准、已撤回或已失效')
        return r

    def approve(self,aid,version,*,reviewer,evidence: RecordRef,qualification_statement,expected_etag):
        text(reviewer); text(qualification_statement)
        with self.repository.transaction():
            a=self.get(aid,version)
            if a.etag!=expected_etag or a.state!='validated' or reviewer==a.creator: raise M1Error('source_unapproved','审核','需完整性校验及独立审核人')
            self._evidence(evidence)
            new=a.model_copy(update=dict(state='approved',evidence_ref=evidence,reviewed_by=reviewer,reviewed_at=now(),qualification_statement=qualification_statement,etag=a.etag+1))
            self.repository._store_aggregate(new,a,transition=True)
        return new

    def publish(self,aid,version,*,publisher,expected_etag):
        text(publisher)
        with self.repository.transaction():
            a=self.get(aid,version)
            latest=self.repository.db.execute('SELECT MAX(version) FROM region_aggregates WHERE id=?',(aid,)).fetchone()[0]
            if latest!=version: raise M1Error('version_conflict','发布','已有更新草稿，不能发布旧待审核版本')
            if a.etag!=expected_etag or a.state!='approved' or publisher in (a.creator,a.reviewed_by): raise M1Error('source_unapproved','发布','需审核且发布人独立于创建和审核人')
            self._evidence(a.evidence_ref)
            service=Module1Service(_JoinedTransaction(self.repository),asset_root=self.asset_root)
            for member in a.members:
                p=member.payload(); deps=member.selected_record_versions
                if member.ref.kind=='source_record':
                    p.update(approval_status='approved',approved_by=a.reviewed_by,approved_at=a.reviewed_at,notes=canonical(a.calibration)+'\n审核用途：'+a.qualification_statement)
                    deps=(a.evidence_ref,)
                r=service._draft(member.ref.kind,p,a.creator,'经显式审核的区域聚合发布',deps,rid=member.ref.record_id,version=version,supersedes=member.supersedes_version)
                service._save(r,None,a.creator,'create_next_version' if member.supersedes_version else 'create')
                report=service.validate_version(r.ref,actor=a.creator)
                if report.errors: raise M1Error(report.errors[0].code,report.errors[0].field,report.errors[0].message)
                service.approve_version(r.ref,reviewer=a.reviewed_by)
                service.publish_version(r.ref,publisher=publisher)
            self._asset(a)
            new=a.model_copy(update=dict(state='published',published_by=publisher,etag=a.etag+1))
            self.repository._store_aggregate(new,a,transition=True)
            prior_versions=self.repository.db.execute("SELECT version FROM region_aggregates WHERE id=? AND version<? AND state='published'",(aid,version)).fetchall()
            for (prior_version,) in prior_versions:
                previous=self.repository.aggregate(self.owner,aid,prior_version)
                self.repository._store_aggregate(previous.model_copy(update=dict(state='superseded',etag=previous.etag+1)),previous,transition=True)
        return new

    def revise(self,aid,version,*,actor):
        text(actor)
        with self.repository.transaction():
            a=self.get(aid,version)
            if a.state not in ('validated','approved','published'): raise M1Error('lifecycle_error','修订','只能从当前校验、审核或发布版本新建修订')
            latest=self.repository.db.execute('SELECT MAX(version) FROM region_aggregates WHERE id=?',(aid,)).fetchone()[0]
            if latest!=version: raise M1Error('version_conflict','修订','已有后续版本')
            members=self._members(a.calibration,a.asset_id,a.asset_sha256,a.pixel_width,a.pixel_height,actor,version=version+1,old=a)
            # Only actually published predecessors may be superseded by ordinary lifecycle.
            fixed=[]
            for r in members:
                prior=self.repository.db.execute('SELECT MAX(version) FROM records WHERE kind=? AND id=? AND status=\'published\'',(r.ref.kind,r.ref.record_id)).fetchone()[0]
                fixed.append(r.model_copy(update=dict(supersedes_version=prior)))
            new=a.model_copy(update=dict(version=version+1,state='draft',creator=actor,etag=1,members=tuple(fixed),evidence_ref=None,reviewed_by=None,reviewed_at=None,qualification_statement=None,published_by=None))
            self.repository._store_aggregate(new,None)
        return new

    def withdraw(self,aid,version,*,actor,reason):
        text(actor); text(reason)
        with self.repository.transaction():
            a=self.get(aid,version)
            if a.state not in ('published','superseded'): raise M1Error('lifecycle_error','撤回','仅可撤回已发布版本')
            service=Module1Service(_JoinedTransaction(self.repository),asset_root=self.asset_root)
            for r in reversed(a.members): service.withdraw_version(r.ref,actor=actor,reason=reason)
            new=a.model_copy(update=dict(state='withdrawn',etag=a.etag+1))
            self.repository._store_aggregate(new,a,transition=True)
        return new
