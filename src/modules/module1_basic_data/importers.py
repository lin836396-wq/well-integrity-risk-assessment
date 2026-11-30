"""Explicit, preview-first UTF8 JSON/CSV/XLSX and well Point GeoJSON I/O.

CSV/XLSX transport schema: one record per row, exactly columns `kind`,
`payload_json`; JSON retains nested fields, units and nulls without coercion.
This avoids guessing the units/types of arbitrary vendor spreadsheet columns.
openpyxl is used only on demand (existing environment 3.1.5, MIT).
"""
from __future__ import annotations
import csv
import hashlib
from pathlib import Path,PureWindowsPath
from typing import Literal,Any,Iterable,TYPE_CHECKING
from pydantic import Field
from .contracts import Contract,Kind,Text,Hash,MODELS,IDS,Issue,RecordRef,RecordVersion,PublicationBundle,canonical,digest,parse_json,real
from .repositories import M1Error
if TYPE_CHECKING:
    from .services import Module1Service

class ImportRow(Contract):
    kind: Kind
    payload_json: Text
class ImportPreview(Contract):
    schema_version: Literal['m1_tabular_import_v1.0']='m1_tabular_import_v1.0'
    relative_path: Text
    sha256: Hash
    size_bytes: int=Field(strict=True,ge=0)
    rows: tuple[ImportRow,...]
    errors: tuple[Issue,...]

def safe_path(root: str | Path,name: str) -> Path:
    if type(name) is not str or not name or any(c in '\\:*?<>"|' or ord(c)<32 for c in name):raise M1Error('input_contract_error','relative_path','unsafe asset path')
    p=Path(name)
    if p.is_absolute() or '..' in p.parts or any(s.endswith(('.', ' ')) or PureWindowsPath(s).is_reserved() for s in p.parts):raise M1Error('input_contract_error','relative_path','absolute/traversal/reserved path')
    root=Path(root).resolve();target=(root/p).resolve()
    if not target.is_relative_to(root) or target==root:raise M1Error('input_contract_error','relative_path','asset root escape')
    return target

def read_preview(root: str | Path,name: str) -> ImportPreview:
    p=safe_path(root,name)
    try:raw=p.read_bytes()
    except OSError as e:raise M1Error('artifact_integrity_error','file',str(e)) from e
    suffix=p.suffix.lower()
    try:
        if suffix=='.json':
            body=parse_json(raw.decode('utf-8'))
            if type(body) is not dict or set(body)!={'schema_version','rows'} or body['schema_version']!='m1_tabular_import_v1.0':raise M1Error('unsupported_schema_version','import','unknown import format')
            rows=body['rows']
        elif suffix=='.csv':
            import io
            reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
            if reader.fieldnames!=['kind','payload_json']:raise ValueError('exact headers kind,payload_json required')
            rows=list(reader)
        elif suffix=='.xlsx':
            from io import BytesIO
            from openpyxl import load_workbook
            book=load_workbook(BytesIO(raw),read_only=True,data_only=False)
            try:
                if book.sheetnames!=['records']:raise ValueError('one records sheet required')
                cells=list(book['records'].iter_rows())
                if any(c.data_type=='f' for row in cells for c in row):raise ValueError('spreadsheet formulas prohibited')
                values=[[c.value for c in row] for row in cells]
                if not values or values[0]!=['kind','payload_json']:raise ValueError('exact headers required')
                rows=[dict(zip(values[0],v,strict=True)) for v in values[1:]]
            finally:book.close()
        elif suffix=='.geojson':
            body=parse_json(raw.decode('utf-8'))
            if type(body) is not dict or set(body)!={'type','features'} or body['type']!='FeatureCollection':raise ValueError('explicit Point FeatureCollection required')
            rows=[]
            for f in body['features']:
                if set(f)!={'type','geometry','properties'} or f['type']!='Feature' or set(f['geometry'])!={'type','coordinates'} or f['geometry']['type']!='Point':raise ValueError('only explicit well Point geometry supported')
                x,y=f['geometry']['coordinates'];data=dict(f['properties'])
                real(x);real(y)
                # Coordinates do not imply WGS84 or metres; properties must agree.
                if data.get('x_m')!=x or data.get('y_m')!=y or not data.get('coordinate_system_id'):raise ValueError('geometry/properties coordinate binding required')
                rows.append({'kind':'well_record','payload_json':canonical(data)})
        else:raise M1Error('input_contract_error','format','supported: JSON CSV XLSX, well Point GeoJSON')
        parsed=tuple(ImportRow.model_validate(r) for r in rows);errors=[]
        for i,r in enumerate(parsed):
            data=parse_json(r.payload_json)
            if type(data) is not dict or set(data)-set(MODELS[r.kind].model_fields):raise ValueError('unknown fields or invalid record object')
            # Fill only internal temporary identifiers to validate the proposed
            # business data; commit always allocates new identifiers/versions.
            if IDS[r.kind] in data or 'version' in data or 'project_version' in data:raise ValueError('import is new drafts only, not identity overwrite')
            probe={**data,IDS[r.kind]:'preview-not-published','project_version' if r.kind=='project_record' else 'version':1 if r.kind=='project_record' else '1'}
            if r.kind=='project_record':probe.update(lifecycle_status='draft',created_at='2000-01-01T00:00:00+00:00',updated_at='2000-01-01T00:00:00+00:00',created_by='preview',updated_by='preview',change_reason='preview')
            try:MODELS[r.kind].model_validate(probe)
            except ValueError as e:errors.append(Issue(code='input_contract_error',field=f'rows.{i}',message=str(e),severity='error',suggested_action='更正字段、单位及来源；不自动归一化。'))
        return ImportPreview(relative_path=name,sha256=hashlib.sha256(raw).hexdigest(),size_bytes=len(raw),rows=parsed,errors=tuple(errors))
    except M1Error:raise
    except (ValueError,TypeError,KeyError,UnicodeError) as e:raise M1Error('input_contract_error','import',str(e)) from e

def commit_preview(service: Module1Service,root: str | Path,preview: ImportPreview,*,confirmed_sha256: str,actor: str,change_reason: str,dependencies: Iterable[RecordRef]=()) -> tuple[RecordVersion,...]:
    preview=ImportPreview.model_validate(preview)
    actual=read_preview(root,preview.relative_path)
    if actual!=preview or confirmed_sha256!=preview.sha256:raise M1Error('artifact_integrity_error','import','preview changed or not explicitly confirmed')
    if preview.errors:raise M1Error('input_contract_error','import','preview contains errors')
    result=[]
    with service.repository.transaction():
        for row in preview.rows:
            draft=service._draft(row.kind,parse_json(row.payload_json),actor,change_reason,dependencies)
            result.append(service._save(draft,None,actor,'import '+preview.relative_path+' sha256='+preview.sha256))
    return tuple(result)

def write_template(root: str | Path,name: str,rows: Iterable[ImportRow | dict[str,Any]]) -> ImportPreview:
    """No overwrite. Caller explicitly supplies rows; no facility presets."""
    p=safe_path(root,name);rows=tuple(ImportRow.model_validate(r) for r in rows)
    if p.exists():raise M1Error('artifact_integrity_error','output','refuse overwrite')
    body=[r.model_dump() for r in rows]
    if p.suffix.lower()=='.json':
        with p.open('x',encoding='utf-8') as f:f.write(canonical(dict(schema_version='m1_tabular_import_v1.0',rows=body)))
    elif p.suffix.lower()=='.csv':
        with p.open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=['kind','payload_json']);w.writeheader();w.writerows(body)
    elif p.suffix.lower()=='.xlsx':
        from openpyxl import Workbook
        wb=Workbook();ws=wb.active;ws.title='records';ws.append(['kind','payload_json'])
        for r in rows:ws.append([r.kind,r.payload_json])
        # Exclusive file open preserves no-overwrite even across competing writers.
        with p.open('xb') as f:wb.save(f)
        wb.close()
    else:raise M1Error('input_contract_error','format','export requires JSON CSV XLSX')
    return read_preview(root,name)

def write_bundle(service: Module1Service,bundle: PublicationBundle,root: str | Path,name: str) -> PublicationBundle:
    b=service.verify_bundle(bundle);p=safe_path(root,name)
    with p.open('x',encoding='utf-8',newline='\n') as f:f.write(b.to_json())
    return service.verify_bundle(p.read_text(encoding='utf-8'))

def read_bundle(service: Module1Service,root: str | Path,name: str) -> PublicationBundle:
    return service.verify_bundle(safe_path(root,name).read_text(encoding='utf-8'))

def export_records(service: Module1Service,refs: Iterable[RecordRef],root: str | Path,name: str) -> tuple[RecordVersion,...]:
    """Version-preserving archive, distinct from new-draft import templates.

    Archive read-back does not import, approve, publish or register downstream
    input. Only the complete registered publication may enter M2.
    """
    records=tuple(service.get_version(r) for r in refs)
    if len({(r.ref.kind,r.ref.record_id,r.ref.version) for r in records})!=len(records):raise M1Error('input_contract_error','refs','duplicate export references')
    rows=[dict(schema_version='m1_record_archive_v1.0',record_json=canonical(r),sha256=digest(r)) for r in records]
    p=safe_path(root,name);fields=['schema_version','record_json','sha256']
    if p.suffix.lower()=='.json':
        with p.open('x',encoding='utf-8') as f:f.write(canonical(rows))
    elif p.suffix.lower()=='.csv':
        with p.open('x',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    elif p.suffix.lower()=='.xlsx':
        from openpyxl import Workbook
        wb=Workbook();ws=wb.active;ws.title='archive';ws.append(fields)
        for row in rows:ws.append([row[k] for k in fields])
        with p.open('xb') as f:wb.save(f)
        wb.close()
    else:raise M1Error('input_contract_error','format','archive supports JSON CSV XLSX')
    actual=read_record_archive(root,name)
    if actual!=records:raise M1Error('artifact_integrity_error','archive','export read-back differs')
    return actual

def read_record_archive(root: str | Path,name: str) -> tuple[RecordVersion,...]:
    """Read/verify historical content without granting publication authority."""
    p=safe_path(root,name);headers=['schema_version','record_json','sha256']
    try:
        if p.suffix.lower()=='.json':rows=parse_json(p.read_text(encoding='utf-8'))
        elif p.suffix.lower()=='.csv':
            with p.open(encoding='utf-8',newline='') as f:
                r=csv.DictReader(f)
                if r.fieldnames!=headers:raise ValueError('invalid archive headers')
                rows=list(r)
        elif p.suffix.lower()=='.xlsx':
            from openpyxl import load_workbook
            wb=load_workbook(p,read_only=True,data_only=False)
            try:
                if wb.sheetnames!=['archive']:raise ValueError('invalid archive sheet')
                cells=list(wb['archive'].iter_rows())
                if any(c.data_type=='f' for row in cells for c in row):raise ValueError('formulas prohibited')
                values=[[c.value for c in row] for row in cells]
                if not values or values[0]!=headers:raise ValueError('invalid archive headers')
                rows=[dict(zip(headers,row,strict=True)) for row in values[1:]]
            finally:wb.close()
        else:raise ValueError('archive supports JSON CSV XLSX')
        result=[]
        for row in rows:
            if type(row) is not dict or set(row)!=set(headers) or row['schema_version']!='m1_record_archive_v1.0':raise ValueError('unsupported archive schema')
            record=RecordVersion.from_json(row['record_json'])
            if row['sha256']!=digest(record) or record.content_sha256!=digest(record.payload()):raise ValueError('archive fingerprint mismatch')
            result.append(record)
        return tuple(result)
    except (OSError,ValueError,TypeError,KeyError) as e:raise M1Error('artifact_integrity_error','archive',str(e)) from e
