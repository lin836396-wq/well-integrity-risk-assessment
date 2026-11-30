"""M1 v0.1.1: shared record-backed publication verification (no solver calls)."""
from .contracts import (PublicationBundle, MODELS, IDS, RecordRef, canonical, digest)


def verify_record_approval(repository, record):
    """Check persisted review/publication history, not caller quality labels."""
    from .repositories import M1Error
    if record.published_at is None or record.approved_at is None or not record.approved_by or not record.published_by:
        raise M1Error('source_unapproved','record','missing completed review/publication')
    if len({record.created_by,record.approved_by,record.published_by})!=3:
        raise M1Error('source_unapproved','record','review role separation required')
    rows=[row for row in repository.audit_rows() if row[3]==canonical(record.ref)]
    positions={}
    for i,row in enumerate(rows):
        if row[2]=='validate':positions['validate']=i
        if row[2]=='approve' and row[1]==record.approved_by:positions['approve']=i
        if row[2]=='publish' and row[1]==record.published_by and row[4]==record.content_sha256:positions['publish']=i
    if not all(k in positions for k in ('validate','approve','publish')) or not positions['validate']<positions['approve']<positions['publish']:
        raise M1Error('source_unapproved','record','persisted review chain missing or inconsistent')


def verify_publication_records(repository, value, *, historical_replay=False):
    """Bind every payload object/quality/version to the exact persisted closure.

    Used on registration and consumption. Historical replay relaxes only current
    lifecycle, never content, source or approval consistency.
    """
    from .repositories import M1Error
    b=PublicationBundle.model_validate(value);ctx=b.payload
    def fail(field,message):raise M1Error('artifact_integrity_error',field,message)
    records={}
    for binding in b.record_hashes:
        ref=binding.ref;key=(ref.kind,ref.record_id)
        if key in records:fail('record_hashes','duplicate record identity')
        r=repository.get(ref)
        if r.lifecycle_status not in (('published','superseded','withdrawn') if historical_replay else ('published',)):
            raise M1Error('source_unapproved',ref.record_id,'not a usable published version')
        verify_record_approval(repository,r)
        if r.content_sha256!=binding.content_sha256:fail(ref.record_id,'record fingerprint differs')
        model=MODELS[ref.kind].model_validate(r.payload())
        ver=model.project_version if ref.kind=='project_record' else model.version
        if getattr(model,IDS[ref.kind])!=ref.record_id or str(ver)!=str(ref.version):fail(ref.record_id,'record identity/version differs')
        records[key]=r
    for r in records.values():
        model=MODELS[r.ref.kind].model_validate(r.payload())
        direct={(d.kind,d.record_id):d for d in r.selected_record_versions}
        required={('source_record',s) for s in getattr(model,'source_record_ids',())}
        if r.ref.kind=='gas_mixture':required.update(('source_record',x.property_source_id) for x in model.components)
        if r.ref.kind=='project_record':required.add(('coordinate_system',model.primary_coordinate_system_id))
        if r.ref.kind=='well_record':
            required.update({('project_record',model.project_id),('coordinate_system',model.coordinate_system_id)})
            cr=direct.get(('coordinate_system',model.coordinate_system_id))
            if cr is None or str(cr.version)!=model.coordinate_system_version:fail('coordinate_system','dependency version differs')
        if not required.issubset(direct) or (r.ref.kind!='source_record' and not any(k[0]=='source_record' for k in direct)):
            fail('selected_record_versions','business source/coordinate/project binding missing')
        for ref in r.selected_record_versions:
            if (ref.kind,ref.record_id) not in records or records[(ref.kind,ref.record_id)].ref!=ref:fail('selected_record_versions','incomplete or conflicting dependency closure')
    def exact(kind,identifier,version):
        r=records.get((kind,identifier))
        if r is None or str(r.ref.version)!=str(version):fail(kind,'nested version not bound to record')
        return MODELS[kind].model_validate(r.payload())
    p=exact('project_record',ctx.project_id,ctx.project_version)
    for kind,obj in (('well_record',ctx.well_default),('gas_mixture',ctx.gas_mixture),('coordinate_system',ctx.coordinate_system)):
        expected=exact(kind,getattr(obj,IDS[kind]),obj.version)
        if canonical(expected)!=canonical(obj):fail(kind,'payload differs from bound database record')
    if p.primary_coordinate_system_id!=ctx.coordinate_system.coordinate_system_id:fail('project','primary CRS mismatch')
    sources=tuple(MODELS['source_record'].model_validate(r.payload()) for r in records.values() if r.ref.kind=='source_record')
    if {canonical(s) for s in sources}!={canonical(s) for s in ctx.source_records} or len(sources)!=len(ctx.source_records):fail('source_records','payload sources differ from bound records')
    # Require exactly the root/dependency closure, not unrelated quality evidence.
    roots=[('project_record',ctx.project_id),('well_record',ctx.well_default.well_id),('gas_mixture',ctx.gas_mixture.gas_mixture_id),('source_record',ctx.base_source_record_id)]
    visited=set()
    def visit(key):
        if key in visited:return
        if key not in records:fail('records','missing root')
        visited.add(key)
        for ref in records[key].selected_record_versions:visit((ref.kind,ref.record_id))
    for key in roots:visit(key)
    if visited!=set(records):fail('records','extraneous record outside publication closure')
    if any(s.approval_status!='approved' for s in sources):raise M1Error('source_unapproved','source_records','unapproved source')
    q='formal' if all(r.quality_status=='formal' for r in records.values()) and all(s.quality_origin in ('engineering_observed','engineering_approved') and s.source_type!='synthetic' for s in sources) else 'screening_only'
    if any(r.quality_status not in ('formal','screening_only') for r in records.values()):raise M1Error('source_unapproved','quality_status','unqualified bound record')
    if ctx.quality_status!=q or b.validation_summary.quality_status!=q:fail('quality_status','quality cannot override bound records')
    if b.validation_summary.content_sha256!=ctx.content_sha256:fail('validation_summary','summary fingerprint mismatch')
    if b.source_asset_hashes!=tuple(sorted({s.sha256 for s in sources if s.sha256})):fail('source_asset_hashes','asset binding mismatch')
    return b
