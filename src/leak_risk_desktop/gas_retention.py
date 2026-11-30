"""Conservative reference audit and duplicate-only garbage collection.

References are scanned before deletion while the M1 write transaction is held.
Unknown/unreadable JSON aborts collection. Used records and current pointers
are always roots. No referenced document or frozen input is ever rewritten.
"""
import json
from pathlib import Path
from common.gas_identity import fingerprint,canonical_components
from common.composition_source import rows_from_percent

def audit(repository,owner,project_path):
    project=Path(project_path).resolve();root=project.parent
    rows=repository.db.execute('SELECT composition_id,version,document,state FROM m1_gas_compositions WHERE owner=?',(owner,)).fetchall()
    ids={r[0] for r in rows};references=set();documents=[]
    # Include all project sibling JSON (scenarios, tasks, immutable inputs,
    # results, editor drafts, audit logs). Exact ID tokens, never names.
    for path in root.rglob('*.json'):
        try:documents.append(json.loads(path.read_text(encoding='utf-8-sig')))
        except (ValueError,OSError) as e:raise ValueError('引用核查不能完成，未清理任何记录：'+str(path)) from e
    # Existing SQLite registries and formal audit records may also reference gas.
    for (table,) in repository.db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        if table in ('m1_gas_compositions','m1_gas_station_links','m1_gas_current','m1_gas_physical_contents','m1_gas_physical_refs'):continue
        quoted='"'+table.replace('"','""')+'"'
        for record in repository.db.execute('SELECT * FROM '+quoted):
            for cell in record:
                if isinstance(cell,str):
                    if cell in ids:references.add(cell)
                    try:documents.append(json.loads(cell))
                    except ValueError: # Text audit rows may contain IDs embedded in messages.
                        references.update(cid for cid in ids if cid in cell)
    def walk(value):
        if isinstance(value,dict):
            for v in value.values():walk(v)
        elif isinstance(value,list):
            for v in value:walk(v)
        elif isinstance(value,str):references.update(cid for cid in ids if cid in value)
    for document in documents:walk(document)
    current=set()
    if repository.db.execute("SELECT 1 FROM sqlite_master WHERE name='m1_gas_current'").fetchone():
        current=set(repository.db.execute('SELECT composition_id,version FROM m1_gas_current WHERE owner=?',(owner,)))
    # Legacy projects have no pointer: keep every latest record until explicit save establishes one.
    latest={cid:max(v for c,v,_,_ in rows if c==cid) for cid in ids}
    groups={};protected=[]
    for cid,version,document,state in rows:
        record=repository.get(owner,cid,version)
        identity=canonical_components(rows_from_percent(record.adopted_mol_percent,record.c6_plus_molar_mass_g_mol))
        key=(record.region_record_id,record.region_version,tuple(sorted(record.station_ids)),fingerprint(identity))
        locked=cid in references or state=='used' or (cid,version) in current or (not current and latest[cid]==version)
        item=dict(composition_id=cid,version=version,document=document,protected=locked)
        groups.setdefault(key,[]).append(item)
        if locked:protected.append((cid,version))
    candidates=[]
    for group in groups.values():
        group.sort(key=lambda x:(not x['protected'],x['composition_id'],x['version']))
        # Retain at least one identical body. Delete only unreferenced duplicates.
        candidates.extend(x for x in group[1:] if not x['protected'])
    return dict(protected_records=protected,candidates=candidates,total_records=len(rows),
                reclaimable_document_bytes=sum(len(x['document'].encode()) for x in candidates))

def clean_duplicates(repository,owner,project_path,audit_path):
    audit_path=Path(audit_path)
    if audit_path.exists():raise ValueError('清理审计文件已存在，不能覆盖。')
    with repository.transaction():
        report=audit(repository,owner,project_path)
        # Durable recovery evidence is created before deleting rows.
        audit_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        with repository.writing():
            for item in report['candidates']:
                args=(item['composition_id'],item['version'])
                repository.db.execute('DELETE FROM m1_gas_station_links WHERE composition_id=? AND version=?',args)
                repository.db.execute('DELETE FROM m1_gas_physical_refs WHERE composition_id=? AND version=?',args)
                repository.db.execute('DELETE FROM m1_gas_compositions WHERE composition_id=? AND version=?',args)
    return report
