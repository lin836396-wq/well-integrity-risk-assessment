"""Optional PDF provenance, stored separately from immutable gas/model contracts."""
import hashlib
import json


def store_report(repository, record, evidence):
    if evidence is None:
        return
    if not repository.db.in_transaction:
        raise ValueError('报告依据必须与气质保存一起完成。')
    text = json.dumps(evidence, ensure_ascii=False, sort_keys=True, allow_nan=False)
    receipt = hashlib.sha256(text.encode('utf-8')).hexdigest()
    repository.db.execute('''CREATE TABLE IF NOT EXISTS m1_gas_pdf_reports(
        owner TEXT NOT NULL, composition_id TEXT NOT NULL, version INTEGER NOT NULL,
        receipt_sha256 TEXT NOT NULL, evidence TEXT NOT NULL,
        PRIMARY KEY(owner,composition_id,version,receipt_sha256))''')
    repository.db.execute('INSERT OR IGNORE INTO m1_gas_pdf_reports VALUES(?,?,?,?,?)',
                         (record.owner_workspace_id, record.composition_id, record.version, receipt, text))


def read_reports(repository, record):
    if not repository.db.execute("SELECT 1 FROM sqlite_master WHERE name='m1_gas_pdf_reports'").fetchone():
        return ()
    result = []
    for receipt, text in repository.db.execute(
        'SELECT receipt_sha256,evidence FROM m1_gas_pdf_reports WHERE owner=? AND composition_id=? AND version=? ORDER BY rowid',
        (record.owner_workspace_id, record.composition_id, record.version)):
        if hashlib.sha256(text.encode('utf-8')).hexdigest() != receipt:
            raise ValueError('气质报告依据校验失败，请检查原项目资料。')
        result.append(json.loads(text))
    return tuple(result)
