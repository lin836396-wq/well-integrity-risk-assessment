"""M1 immutable publication service. Exact dependencies, never auto-latest."""
from __future__ import annotations
from datetime import datetime
from uuid import uuid4
from pathlib import Path
import hashlib
from typing import Any
from pydantic import ValidationError, TypeAdapter
from .contracts import (MODELS,IDS,Kind,Text,Version,RecordRef,RecordVersion,SourceRecord,CoordinateSystem,
                        WellRecord,GasMixture,ProjectRecord,Issue,ValidationReport,PublicationBundle,
                        M1ToM2Context,PublishedBinding,CONTEXT_SCHEMA,canonical,digest,parse_json)
from .repositories import Repository,M1Error

def now():return datetime.now().astimezone().isoformat()
def text(v):return TypeAdapter(Text).validate_python(v)
def error(code,field,message):return Issue(code=code,field=field,message=message,severity='error',suggested_action='核对原始记录、精确版本及来源；禁止隐式补值。')
def parse_record(kind,data):
    try:return MODELS[kind].model_validate(data)
    except ValidationError as e:
        code='composition_error' if kind=='gas_mixture' else 'input_contract_error'
        raise M1Error(code,kind,str(e)) from e

class Module1Service:
    def __init__(self,repository: Repository,*,asset_root: str | Path | None=None):
        self.repository=repository;self.asset_root=None if asset_root is None else Path(asset_root).resolve()
    def register_source_asset(self,relative_path: str) -> tuple[str,str]:
        from .importers import safe_path
        if self.asset_root is None:raise M1Error('artifact_integrity_error','asset_root','explicit asset root required')
        p=safe_path(self.asset_root,relative_path)
        try:raw=p.read_bytes()
        except OSError as e:raise M1Error('artifact_integrity_error','asset',str(e)) from e
        h=hashlib.sha256(raw).hexdigest();aid=uuid4().hex
        with self.repository.transaction():
            self.repository.put_asset(aid,relative_path,len(raw),h)
            if p.read_bytes()!=raw:raise M1Error('artifact_integrity_error','asset','asset changed during registration')
        return aid,h
    def _verify_asset(self,source):
        if source.file_asset_id is None:return
        from .importers import safe_path
        name,size,h=self.repository.get_asset(source.file_asset_id)
        if self.asset_root is None:raise M1Error('artifact_integrity_error','asset_root','asset root unavailable')
        try:raw=safe_path(self.asset_root,name).read_bytes()
        except OSError as e:raise M1Error('artifact_integrity_error','asset',str(e)) from e
        if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=h or h!=source.sha256:raise M1Error('artifact_integrity_error','asset','asset size/hash mismatch')
    def _refs(self,refs):
        parsed=tuple(RecordRef.model_validate(r) for r in refs)
        keys=[(r.kind,r.record_id) for r in parsed]
        if len(set(keys))!=len(keys):raise M1Error('input_contract_error','selected_record_versions','duplicate or ambiguous dependency')
        return tuple(sorted(parsed,key=lambda r:(r.kind,r.record_id,r.version)))
    def _draft(self,kind,data,actor,reason,refs,*,rid=None,version=1,supersedes=None):
        TypeAdapter(Kind).validate_python(kind);text(actor);text(reason)
        if type(data) is not dict:raise M1Error('input_contract_error',kind,'draft data must be dict')
        # Drafts may be incomplete, but extra keys and non-JSON numbers are never allowed.
        unknown=set(data)-set(MODELS[kind].model_fields)
        if unknown:raise M1Error('input_contract_error',kind,f'unknown fields: {sorted(unknown)}')
        payload=parse_json(canonical(data));rid=rid or uuid4().hex;t=now()
        payload[IDS[kind]]=rid;payload['project_version' if kind=='project_record' else 'version']=version if kind=='project_record' else str(version)
        if kind=='project_record':
            payload.update(lifecycle_status='draft',created_at=t,updated_at=t,created_by=actor,updated_by=actor,change_reason=reason,content_sha256=None)
        return RecordVersion(ref=RecordRef(kind=kind,record_id=rid,version=version),lifecycle_status='draft',
            payload_json=canonical(payload),content_sha256=digest(payload),etag=1,quality_status='not_judged',
            selected_record_versions=self._refs(refs),created_at=t,updated_at=t,created_by=actor,updated_by=actor,
            change_reason=reason,supersedes_version=supersedes,approved_by=None,approved_at=None,
            published_by=None,published_at=None,withdrawn_by=None,withdrawn_at=None,withdrawal_reason=None)
    def _save(self,r,old,actor,action):
        with self.repository._service_write(action,actor,self.asset_root):
            self.repository.put(r,old.etag if old else None)
        self.repository.audit(at=now(),actor=actor,action=action,ref=r.ref,content_sha256=r.content_sha256,detail=r.change_reason)
        return r
    def create_draft(self,kind: Kind,data: dict[str,Any],*,actor: str,change_reason: str,dependencies=()) -> RecordVersion:
        if IDS.get(kind) in data or 'version' in data or 'project_version' in data:raise M1Error('input_contract_error','identity','create allocates stable identity and version')
        r=self._draft(kind,data,actor,change_reason,dependencies)
        with self.repository.transaction():return self._save(r,None,actor,'create_draft')
    def update_draft(self,ref: RecordRef,updates: dict[str,Any],*,expected_etag: int,actor: str,change_reason: str,dependencies=None) -> RecordVersion:
        text(actor);text(change_reason);TypeAdapter(Version).validate_python(expected_etag)
        with self.repository.transaction():
            old=self.repository.get(ref)
            if old.lifecycle_status!='draft':raise M1Error('immutable_version','lifecycle_status','only drafts may be edited')
            if old.etag!=expected_etag:raise M1Error('version_conflict','etag','stale draft')
            reserved={IDS[ref.kind],'version','project_version','content_sha256','definition_sha256','composition_sha256','lifecycle_status','created_at','created_by','updated_at','updated_by'}
            if set(updates)&reserved or set(updates)-set(MODELS[ref.kind].model_fields):raise M1Error('input_contract_error','updates','identity/audit/unknown field update')
            p=old.payload();p.update(updates);canonical(p)
            if ref.kind=='project_record':p.update(updated_at=now(),updated_by=actor,change_reason=change_reason)
            r=old.model_copy(update=dict(payload_json=canonical(p),content_sha256=digest(p),etag=old.etag+1,updated_at=now(),updated_by=actor,change_reason=change_reason,
                selected_record_versions=old.selected_record_versions if dependencies is None else self._refs(dependencies)))
            return self._save(r,old,actor,'update_draft')
    def _validate(self,r):
        errors=[];warnings=[];typed=None;deps=[]
        try:typed=MODELS[r.ref.kind].model_validate(r.payload())
        except ValidationError as e:
            for x in e.errors():
                code='unit_mismatch' if 'length_unit' in x['loc'] else 'composition_error' if r.ref.kind=='gas_mixture' else 'input_contract_error'
                errors.append(error(code,'.'.join(map(str,x['loc'])) or r.ref.kind,x['msg']))
        for ref in r.selected_record_versions:
            try:
                d=self.repository.get(ref)
                if d.lifecycle_status!='published':raise M1Error('source_unapproved',ref.record_id,'dependency is not currently published')
                MODELS[ref.kind].model_validate(d.payload());deps.append(d)
            except (M1Error,ValidationError) as e:errors.append(error(getattr(e,'code','input_contract_error'),ref.record_id,str(e)))
        # A withdrawn transitive source must not be laundered by its still-
        # published parent. Check the closure without rewriting any reference.
        seen={}
        def check_dependency(d):
            key=(d.ref.kind,d.ref.record_id)
            if key in seen:
                if seen[key]!=d.ref.version:errors.append(error('version_conflict',d.ref.record_id,'mixed transitive versions'))
                return
            seen[key]=d.ref.version
            if d.ref.kind=='source_record':
                try:self._verify_asset(SourceRecord.model_validate(d.payload()))
                except M1Error as e:errors.append(error(e.code,e.field,str(e)))
            for ref in d.selected_record_versions:
                try:
                    child=self.repository.get(ref)
                    if child.lifecycle_status!='published':raise M1Error('source_unapproved',ref.record_id,'transitive dependency no longer published')
                    check_dependency(child)
                except M1Error as e:errors.append(error(e.code,e.field,str(e)))
        for d in deps:check_dependency(d)
        sources=[SourceRecord.model_validate(d.payload()) for d in deps if d.ref.kind=='source_record']
        source_ids={s.source_record_id for s in sources}
        if isinstance(typed,SourceRecord):sources.append(typed)
        elif not sources:errors.append(error('source_unapproved','source_record_ids','explicit published source dependencies required'))
        if typed is not None:
            requested=set(getattr(typed,'source_record_ids',()))
            if not requested.issubset(source_ids):errors.append(error('source_unapproved','source_record_ids','source IDs missing from version bindings'))
            if isinstance(typed,GasMixture) and not {c.property_source_id for c in typed.components}.issubset(source_ids):errors.append(error('source_unapproved','components.property_source_id','property evidence missing'))
            if isinstance(typed,(ProjectRecord,WellRecord)):
                coords=[CoordinateSystem.model_validate(d.payload()) for d in deps if d.ref.kind=='coordinate_system']
                cid=typed.primary_coordinate_system_id if isinstance(typed,ProjectRecord) else typed.coordinate_system_id
                c=next((c for c in coords if c.coordinate_system_id==cid),None)
                if c is None:errors.append(error('coordinate_mismatch','coordinate_system','explicit coordinate version required'))
                elif isinstance(typed,WellRecord):
                    if c.version!=typed.coordinate_system_version or c.crs_type=='geographic':errors.append(error('coordinate_mismatch','coordinate_system','local metre coordinates cannot use geographic CRS or mismatched version'))
                    if typed.ground_elevation_m is not None and c.vertical_datum is None:errors.append(error('coordinate_mismatch','ground_elevation_m','vertical datum required'))
                    if not any(d.ref.kind=='project_record' and d.ref.record_id==typed.project_id for d in deps):errors.append(error('input_contract_error','project_id','exact published project binding required'))
            for s in sources:
                if s.approval_status!='approved':errors.append(error('source_unapproved','approval_status','unapproved/withdrawn source cannot publish'))
                try:self._verify_asset(s)
                except M1Error as e:errors.append(error(e.code,e.field,str(e)))
        quality='formal'
        if any(s.quality_origin in ('development_synthetic','test_fixture') or s.source_type=='synthetic' for s in sources) or any(d.quality_status!='formal' for d in deps):quality='screening_only'
        if errors:quality='invalid'
        if quality=='formal' and r.lifecycle_status not in ('published','superseded','withdrawn'):
            quality='not_judged'
        return ValidationReport(errors=tuple(errors),warnings=tuple(warnings),quality_status=quality,content_sha256=r.content_sha256)
    def validate_record(self,ref: RecordRef) -> ValidationReport:return self._validate(self.repository.get(ref))
    def validate_version(self,ref: RecordRef,*,actor: str) -> ValidationReport:
        text(actor)
        with self.repository.transaction():
            old=self.repository.get(ref)
            if old.lifecycle_status!='draft':raise M1Error('lifecycle_error','lifecycle_status','expected draft')
            report=self._validate(old)
            if report.errors:return report
            r=old.model_copy(update=dict(lifecycle_status='validated',quality_status=report.quality_status,etag=old.etag+1,updated_at=now(),updated_by=actor))
            self._save(r,old,actor,'validate');return report
    def approve_version(self,ref: RecordRef,*,reviewer: str) -> RecordVersion:
        text(reviewer)
        with self.repository.transaction():
            old=self.repository.get(ref)
            if old.lifecycle_status!='validated' or reviewer==old.created_by:raise M1Error('source_unapproved','reviewer','validated record and separate reviewer required')
            r=old.model_copy(update=dict(approved_by=reviewer,approved_at=now(),etag=old.etag+1))
            return self._save(r,old,reviewer,'approve')
    def publish_version(self,ref: RecordRef,*,publisher: str) -> RecordVersion:
        text(publisher)
        with self.repository.transaction():
            old=self.repository.get(ref)
            if old.lifecycle_status!='validated' or old.approved_by is None or publisher in (old.approved_by,old.created_by):raise M1Error('source_unapproved','publish','validated, reviewed record and separate publisher required')
            report=self._validate(old)
            if report.errors:raise M1Error(report.errors[0].code,report.errors[0].field,report.errors[0].message)
            # Only this reviewed publication transition can grant formal quality.
            quality='formal' if report.quality_status=='not_judged' else report.quality_status
            p=MODELS[ref.kind].model_validate(old.payload()).model_dump(mode='json')
            if ref.kind=='coordinate_system':p['definition_sha256']=digest({k:v for k,v in p.items() if k!='definition_sha256'})
            if ref.kind=='gas_mixture':p['composition_sha256']=digest(p['components'])
            if ref.kind=='project_record':
                p['lifecycle_status']='published';p['content_sha256']=digest({k:v for k,v in p.items() if k!='content_sha256'})
            if old.supersedes_version is not None:
                previous=self.repository.get(ref.model_copy(update={'version':old.supersedes_version}))
                if previous.lifecycle_status!='published':raise M1Error('version_conflict','supersedes_version','previous version is no longer current')
                changed=previous.model_copy(update=dict(lifecycle_status='superseded',etag=previous.etag+1))
                self._save(changed,previous,publisher,'supersede')
            r=old.model_copy(update=dict(lifecycle_status='published',payload_json=canonical(p),content_sha256=digest(p),quality_status=quality,
                 published_by=publisher,published_at=now(),etag=old.etag+1,updated_at=now(),updated_by=publisher))
            return self._save(r,old,publisher,'publish')
    def create_next_version(self,ref: RecordRef,*,actor: str,change_reason: str) -> RecordVersion:
        with self.repository.transaction():
            old=self.repository.get(ref)
            if old.lifecycle_status!='published':raise M1Error('lifecycle_error','version','new version must name current published predecessor')
            p=old.payload()
            for k in ('content_sha256','composition_sha256','definition_sha256'):
                if k in p:p[k]=None
            r=self._draft(ref.kind,p,actor,change_reason,old.selected_record_versions,rid=ref.record_id,version=self.repository.next_version(ref),supersedes=ref.version)
            return self._save(r,None,actor,'create_next_version')
    def withdraw_version(self,ref: RecordRef,*,actor: str,reason: str) -> RecordVersion:
        text(actor);text(reason)
        with self.repository.transaction():
            old=self.repository.get(ref)
            if old.lifecycle_status not in ('published','superseded'):raise M1Error('lifecycle_error','withdraw','only released versions may be withdrawn')
            r=old.model_copy(update=dict(lifecycle_status='withdrawn',withdrawn_by=actor,withdrawn_at=now(),withdrawal_reason=reason,etag=old.etag+1))
            return self._save(r,old,actor,'withdraw: '+reason)
    def get_version(self,ref: RecordRef) -> RecordVersion:return self.repository.get(ref)
    def get_current_version(self,kind: Kind,record_id: str) -> RecordVersion:return self.repository.current(kind,record_id)
    def diff_versions(self,left: RecordRef,right: RecordRef) -> dict[str,tuple[Any,Any]]:
        a=self.repository.get(left).payload();b=self.repository.get(right).payload()
        return {k:(a.get(k),b.get(k)) for k in sorted(set(a)|set(b)) if a.get(k)!=b.get(k)}
    def list_downstream_references(self,ref: RecordRef) -> tuple[str,...]:return self.repository.references(ref)
    def build_publication_bundle(self,*,project: RecordRef,well: RecordRef,mixture: RecordRef,base_source: RecordRef,publisher: str) -> PublicationBundle:
        text(publisher)
        for value,kind in ((project,'project_record'),(well,'well_record'),(mixture,'gas_mixture'),(base_source,'source_record')):
            if RecordRef.model_validate(value).kind!=kind:raise M1Error('input_contract_error',kind,'wrong reference type')
        with self.repository.transaction():
            roots=self._refs((project,well,mixture,base_source));all_records={}
            def visit(ref):
                key=(ref.kind,ref.record_id)
                if key in all_records:
                    if all_records[key].ref!=ref:raise M1Error('version_conflict',ref.record_id,'mixed dependency versions')
                    return
                r=self.repository.get(ref)
                if r.lifecycle_status!='published':raise M1Error('source_unapproved',ref.record_id,'only current published data may create a new bundle')
                if r.quality_status not in ('formal','screening_only'):raise M1Error('source_unapproved',ref.record_id,'unqualified record')
                if r.ref.kind=='source_record':self._verify_asset(SourceRecord.model_validate(r.payload()))
                all_records[key]=r
                for d in r.selected_record_versions:visit(d)
            for r in roots:visit(r)
            p=ProjectRecord.model_validate(self.repository.get(project).payload());w=WellRecord.model_validate(self.repository.get(well).payload());g=GasMixture.model_validate(self.repository.get(mixture).payload())
            c=next((CoordinateSystem.model_validate(r.payload()) for r in all_records.values() if r.ref.kind=='coordinate_system' and r.ref.record_id==w.coordinate_system_id),None)
            if c is None or p.primary_coordinate_system_id!=c.coordinate_system_id:raise M1Error('coordinate_mismatch','primary_coordinate_system_id','well must use selected project primary local CRS')
            refs=self._refs([r.ref for r in all_records.values()]);sources=tuple(SourceRecord.model_validate(all_records[(r.kind,r.record_id)].payload()) for r in refs if r.kind=='source_record')
            q='formal' if all(r.quality_status=='formal' for r in all_records.values()) else 'screening_only'
            t=now();bid=uuid4().hex
            fields=dict(schema_version=CONTEXT_SCHEMA,project_id=p.project_id,project_version=p.project_version,coordinate_system=c,well_default=w,gas_mixture=g,
                h2s_mole_fraction=next(x.mole_fraction for x in g.components if x.component_id=='H2S'),composition_unit='mol/mol',molar_mass_unit='kg/mol',coordinate_unit='m',
                ground_elevation_status='unknown' if w.ground_elevation_m is None else 'available',surface_category_status='unknown' if w.surface_category_default is None else 'available',
                base_source_record_id=base_source.record_id,source_records=sources,selected_record_versions=refs,quality_status=q,bundle_id=bid,published_at=t,published_by=publisher)
            # Normalize nested models before hashing.
            raw={k:([x.model_dump(mode='json') for x in v] if isinstance(v,tuple) else v.model_dump(mode='json') if hasattr(v,'model_dump') else v) for k,v in fields.items()}
            context=M1ToM2Context(**fields,content_sha256=digest(raw))
            bundle=PublicationBundle(bundle_id=bid,schema_version=CONTEXT_SCHEMA,target_module='module2',project_id=p.project_id,project_version=p.project_version,
                record_hashes=tuple(PublishedBinding(ref=r,content_sha256=all_records[(r.kind,r.record_id)].content_sha256) for r in refs),
                selected_record_versions=refs,payload=context,payload_sha256=digest(context),source_asset_hashes=tuple(sorted({s.sha256 for s in sources if s.sha256})),
                validation_summary=ValidationReport(errors=(),warnings=(),quality_status=q,content_sha256=context.content_sha256),published_at=t,published_by=publisher)
            self.repository.put_bundle(bundle)
            self.repository.audit(at=t,actor=publisher,action='publish_bundle',ref=project,content_sha256=digest(bundle),detail=bid)
            return bundle
    def verify_bundle(self,value: PublicationBundle | dict[str,Any] | str,*,historical_replay: bool=False) -> PublicationBundle:
        if type(historical_replay) is not bool:raise M1Error('input_contract_error','historical_replay','strict boolean required')
        try:
            if isinstance(value,str):value=parse_json(value)
            if isinstance(value,dict) and value.get('schema_version')!=CONTEXT_SCHEMA:raise M1Error('unsupported_schema_version','schema_version','unsupported context schema')
            b=PublicationBundle.model_validate(value)
            stored=self.repository.get_bundle(b.bundle_id)
            if canonical(b)!=canonical(stored):raise M1Error('artifact_integrity_error','bundle','not equal to registered publication')
            from .publication import verify_publication_records
            verify_publication_records(self.repository,b,historical_replay=historical_replay)
            for binding in b.record_hashes:
                ref=binding.ref
                r=self.repository.get(ref)
                if r.content_sha256!=binding.content_sha256:raise M1Error('artifact_integrity_error',ref.record_id,'published version no longer matches bound content hash')
                if r.lifecycle_status!='published' and not historical_replay:raise M1Error('source_unapproved',ref.record_id,'superseded/withdrawn record is historical only')
                if r.published_at is None:raise M1Error('source_unapproved',ref.record_id,'record was never published')
                if ref.kind=='source_record' and not historical_replay:self._verify_asset(SourceRecord.model_validate(r.payload()))
            return b
        except ValidationError as e:raise M1Error('input_contract_error','publication_bundle',str(e)) from e
    def export_m2_context(self,value: PublicationBundle | dict[str,Any] | str) -> M1ToM2Context:
        ctx=self.verify_bundle(value).payload
        if ctx.quality_status!='formal':
            raise M1Error('source_unapproved','quality_status','screening publication is archive/review only, not a formal M2 input')
        return ctx
