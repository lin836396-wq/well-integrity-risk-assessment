"""SQLite v2: guarded writes, immutable publication and record foreign keys.

The host owns authentication and filesystem permissions. Guards enforce normal
public Python/SQL entry points, not hostile in-process monkeypatching or a DBA
who removes database triggers. SHA256 is an integrity fingerprint, not a signature.
"""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol, Iterator
import sqlite3
from .contracts import RecordRef, RecordVersion, PublicationBundle, canonical, digest

class M1Error(ValueError):
    def __init__(self,code: str,field: str,message: str):
        super().__init__(message);self.code=code;self.field=field
    def as_dict(self):
        return dict(code=self.code,field=self.field,message=str(self),severity='error',suggested_action='核对来源、版本、批准状态及完整性；不得补值或绕过门禁。')

class Repository(Protocol):
    def _service_write(self,action: str,actor: str,asset_root=None): ...
    def transaction(self): ...
    def get(self,ref: RecordRef) -> RecordVersion: ...
    def put(self,value: RecordVersion,expected_etag: int | None) -> None: ...
    def current(self,kind: str,record_id: str) -> RecordVersion: ...
    def put_bundle(self,bundle: PublicationBundle) -> None: ...
    def get_bundle(self,bundle_id: str) -> PublicationBundle: ...
    def next_version(self,ref: RecordRef) -> int: ...
    def audit(self,*,at: str,actor: str,action: str,ref: RecordRef,content_sha256: str,detail: str='') -> None: ...
    def audit_rows(self) -> tuple: ...
    def references(self,ref: RecordRef) -> tuple[str,...]: ...
    def put_asset(self,asset_id: str,relative_path: str,size_bytes: int,sha256: str) -> None: ...
    def get_asset(self,asset_id: str) -> tuple[str,int,str]: ...

DDL='''
CREATE TABLE records(kind TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,status TEXT NOT NULL,
 etag INTEGER NOT NULL,payload TEXT NOT NULL,document TEXT NOT NULL,PRIMARY KEY(kind,id,version));
CREATE UNIQUE INDEX one_published ON records(kind,id) WHERE status='published';
CREATE TRIGGER preserve_published_payload BEFORE UPDATE ON records
 WHEN OLD.status IN ('published','superseded','withdrawn') AND NEW.payload!=OLD.payload
 BEGIN SELECT RAISE(ABORT,'published payload immutable'); END;
CREATE TABLE audit(sequence INTEGER PRIMARY KEY,at TEXT NOT NULL,actor TEXT NOT NULL,action TEXT NOT NULL,
 reference TEXT NOT NULL,content_sha256 TEXT NOT NULL,detail TEXT NOT NULL);
CREATE TABLE bundles(id TEXT PRIMARY KEY,document TEXT NOT NULL,sha256 TEXT NOT NULL);
CREATE TABLE assets(id TEXT PRIMARY KEY,relative_path TEXT NOT NULL,size_bytes INTEGER NOT NULL,sha256 TEXT NOT NULL);
CREATE TABLE downstream_refs(bundle_id TEXT NOT NULL,kind TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,
 PRIMARY KEY(bundle_id,kind,id,version),FOREIGN KEY(bundle_id) REFERENCES bundles(id));
PRAGMA user_version=1;
'''

# Persistent triggers fail closed even from an external SQLite connection,
# where the private writer function is not registered. Referential constraints
# are real SQLite FKs, not merely a PRAGMA setting or an application convention.
V2_DDL=[
    'DROP TRIGGER preserve_published_payload',
    '''CREATE TABLE record_dependencies(kind TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,
       dep_kind TEXT NOT NULL,dep_id TEXT NOT NULL,dep_version INTEGER NOT NULL,
       PRIMARY KEY(kind,id,version,dep_kind,dep_id),
       FOREIGN KEY(kind,id,version) REFERENCES records(kind,id,version),
       FOREIGN KEY(dep_kind,dep_id,dep_version) REFERENCES records(kind,id,version))''',
    '''CREATE TABLE downstream_refs_v2(bundle_id TEXT NOT NULL,kind TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,
       PRIMARY KEY(bundle_id,kind,id,version),FOREIGN KEY(bundle_id) REFERENCES bundles(id),
       FOREIGN KEY(kind,id,version) REFERENCES records(kind,id,version))''',
    'INSERT INTO downstream_refs_v2 SELECT * FROM downstream_refs',
    'DROP TABLE downstream_refs',
    'ALTER TABLE downstream_refs_v2 RENAME TO downstream_refs',
]

def _guards():
    for table in ('records','record_dependencies','bundles','downstream_refs','audit','assets'):
        for action in ('INSERT','UPDATE','DELETE'):
            yield f'''CREATE TRIGGER guard_{table}_{action.lower()} BEFORE {action} ON {table}
                WHEN m1_authorized_write() != 1
                BEGIN SELECT RAISE(ABORT,'M1 controlled write required'); END'''
    yield '''CREATE TRIGGER preserve_released BEFORE UPDATE ON records
        WHEN OLD.status IN ('published','superseded','withdrawn') AND
        (NEW.payload!=OLD.payload OR NEW.kind!=OLD.kind OR NEW.id!=OLD.id OR NEW.version!=OLD.version
         OR (OLD.status='published' AND NEW.status NOT IN ('published','superseded','withdrawn'))
         OR (OLD.status='superseded' AND NEW.status NOT IN ('superseded','withdrawn'))
         OR (OLD.status='withdrawn' AND NEW.status!='withdrawn')
         OR json_extract(NEW.document,'$.selected_record_versions') != json_extract(OLD.document,'$.selected_record_versions')
         OR json_extract(NEW.document,'$.quality_status') != json_extract(OLD.document,'$.quality_status'))
        BEGIN SELECT RAISE(ABORT,'published record immutable'); END'''
    yield '''CREATE TRIGGER no_released_delete BEFORE DELETE ON records
        WHEN OLD.status IN ('published','superseded','withdrawn')
        BEGIN SELECT RAISE(ABORT,'released record cannot be deleted'); END'''

class SQLiteRepository:
    """One connection per service instance; callers open separate instances concurrently.

    BEGIN IMMEDIATE + etag prevents lost updates and duplicate publication.
    No deletion API. File permissions/account authentication remain host-owned.
    """
    def __init__(self,path: str | Path,*,readonly: bool=False):
        if type(readonly) is not bool: raise M1Error('input_contract_error','readonly','strict bool required')
        self.path=Path(path).resolve();self._depth=0;self._sql_write=0;self._action=None
        try:
            uri=self.path.as_uri()+('?mode=ro' if readonly else '?mode=rwc')
            self.db=sqlite3.connect(uri,uri=True,isolation_level=None,timeout=5)
            self.db.create_function('m1_authorized_write',0,lambda:self._sql_write)
            self.db.execute('PRAGMA foreign_keys=ON')
            ver=self.db.execute('PRAGMA user_version').fetchone()[0]
            if ver==0 and not readonly:
                if self.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise M1Error('unsupported_schema_version','database','unversioned existing database')
                self.db.executescript('BEGIN IMMEDIATE;'+DDL+'COMMIT;')
                self._upgrade_empty_or_checked()
            elif ver==1 and not readonly:
                raise M1Error('migration_required','database','v1 is read-only; explicitly migrate a validated working copy')
            elif ver not in (1,2): raise M1Error('unsupported_schema_version','database',f'Unsupported DB version {ver}')
            if self.db.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise M1Error('artifact_integrity_error','database','SQLite integrity check failed')
            if self.db.execute('PRAGMA foreign_key_check').fetchall():raise M1Error('artifact_integrity_error','database','foreign key violation')
            if self.db.execute('PRAGMA user_version').fetchone()[0]==2:
                expected={f'guard_{t}_{a}' for t in ('records','record_dependencies','bundles','downstream_refs','audit','assets') for a in ('insert','update','delete')}|{'preserve_released','no_released_delete'}
                actual={x[0] for x in self.db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
                if not expected.issubset(actual):raise M1Error('artifact_integrity_error','database','missing persistence guards')
            self.db.set_authorizer(self._authorize_schema)
        except BaseException as e:
            if hasattr(self,'db'):self.db.close()
            if isinstance(e,sqlite3.Error):raise M1Error('database_transaction_error','database',str(e)) from e
            raise
    def _upgrade_empty_or_checked(self):
        """Atomic v1->v2 DDL; caller must prevalidate nonempty v1 archives."""
        with self.transaction():
            for sql in V2_DDL:self.db.execute(sql)
            for row in self.db.execute('SELECT document FROM records').fetchall():
                r=self._decode(row)
                for d in r.selected_record_versions:
                    self.db.execute('INSERT INTO record_dependencies VALUES (?,?,?,?,?,?)',(r.ref.kind,r.ref.record_id,r.ref.version,d.kind,d.record_id,d.version))
            for sql in _guards():self.db.execute(sql)
            self.db.execute('PRAGMA user_version=2')

    @classmethod
    def migrate_v1(cls,path: str | Path) -> None:
        """Explicit atomic migration; never changes record or publication bytes.

        Validate a read-only connection before opening the same file for an
        exclusive transaction, then repeat validation under the write lock.
        Corrupt/unreviewed legacy publication is rejected, not auto-approved.
        """
        legacy=cls(path,readonly=True)
        try:
            if legacy.db.execute('PRAGMA user_version').fetchone()[0]!=1:raise M1Error('migration_required','database','expected v1')
            legacy._validate_legacy()
            legacy.db.close()
            legacy.db=sqlite3.connect(legacy.path.as_uri()+'?mode=rw',uri=True,isolation_level=None,timeout=5)
            legacy.db.execute('PRAGMA foreign_keys=ON')
            # _upgrade uses its own transaction. Hold the lock through validation
            # and DDL by using this single explicit transaction here.
            with legacy.transaction():
                if legacy.db.execute('PRAGMA user_version').fetchone()[0]!=1:raise M1Error('migration_required','database','concurrent schema change')
                legacy._validate_legacy()
                for sql in V2_DDL:legacy.db.execute(sql)
                for row in legacy.db.execute('SELECT document FROM records').fetchall():
                    r=legacy._decode(row)
                    for d in r.selected_record_versions:legacy.db.execute('INSERT INTO record_dependencies VALUES (?,?,?,?,?,?)',(r.ref.kind,r.ref.record_id,r.ref.version,d.kind,d.record_id,d.version))
                for sql in _guards():legacy.db.execute(sql)
                legacy.db.execute('PRAGMA user_version=2')
        finally:legacy.close()

    def _validate_legacy(self):
        from .publication import verify_record_approval,verify_publication_records
        for row in self.db.execute('SELECT document FROM records').fetchall():
            r=self._decode(row);self.get(r.ref)
            if r.lifecycle_status in ('published','superseded','withdrawn'):verify_record_approval(self,r)
            elif r.quality_status=='formal':raise M1Error('source_unapproved','quality_status','legacy unreviewed formal record requires correction, not automatic migration')
            for dep in r.selected_record_versions:self.get(dep)
        for (bid,) in self.db.execute('SELECT id FROM bundles').fetchall():verify_publication_records(self,self.get_bundle(bid),historical_replay=True)
        if self.db.execute('SELECT 1 FROM downstream_refs d LEFT JOIN records r ON d.kind=r.kind AND d.id=r.id AND d.version=r.version WHERE r.id IS NULL').fetchone():raise M1Error('artifact_integrity_error','references','legacy orphan reference')

    @contextmanager
    def _service_write(self,action: str,actor: str,asset_root=None):
        """Internal service transition scope, not a public approval API."""
        if self._action is not None:raise M1Error('lifecycle_error','transition','nested authority')
        self._action=(action,actor,asset_root)
        try:yield
        finally:self._action=None

    @contextmanager
    def _sql(self):
        self._writing();self._sql_write+=1
        try:yield
        finally:self._sql_write-=1
    def close(self): self.db.close()
    def _authorize_schema(self,action,arg1,arg2,database,trigger):
        # Application connection cannot remove the guards or disable FK checks.
        schema_actions={sqlite3.SQLITE_DROP_TABLE,sqlite3.SQLITE_DROP_TRIGGER,sqlite3.SQLITE_DROP_INDEX,sqlite3.SQLITE_ALTER_TABLE,sqlite3.SQLITE_CREATE_TRIGGER,sqlite3.SQLITE_CREATE_TABLE,sqlite3.SQLITE_CREATE_INDEX}
        if action in schema_actions:return sqlite3.SQLITE_DENY
        if action==sqlite3.SQLITE_PRAGMA and arg2 is not None and arg1.lower() in ('foreign_keys','user_version','writable_schema','recursive_triggers'):return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    @contextmanager
    def transaction(self) -> Iterator['SQLiteRepository']:
        if self._depth: raise M1Error('database_transaction_error','transaction','nested transaction prohibited')
        try:
            self.db.execute('BEGIN IMMEDIATE');self._depth=1
            yield self
            self.db.execute('COMMIT')
        except BaseException as e:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            if isinstance(e,sqlite3.Error): raise M1Error('database_transaction_error','transaction',str(e)) from e
            raise
        finally:self._depth=0
    def _writing(self):
        if not self._depth: raise M1Error('database_transaction_error','transaction','explicit transaction required')
    def _decode(self,row):
        if row is None: raise M1Error('input_contract_error','record','exact record/version not found')
        try:
            value=RecordVersion.from_json(row[0])
            if digest(value.payload())!=value.content_sha256: raise ValueError('record fingerprint mismatch')
            return value
        except ValueError as e: raise M1Error('artifact_integrity_error','record',str(e)) from e
    def get(self,ref: RecordRef) -> RecordVersion:
        ref=RecordRef.model_validate(ref)
        row=self.db.execute('SELECT document,status,etag,payload FROM records WHERE kind=? AND id=? AND version=?',(ref.kind,ref.record_id,ref.version)).fetchone()
        value=self._decode(row)
        if value.ref!=ref:raise M1Error('artifact_integrity_error','record','identity/index mismatch')
        if (value.lifecycle_status,value.etag,value.payload_json)!=row[1:]:raise M1Error('artifact_integrity_error','record','record index/metadata mismatch')
        return value
    def current(self,kind: str,record_id: str) -> RecordVersion:
        row=self.db.execute("SELECT version FROM records WHERE kind=? AND id=? AND status='published'",(kind,record_id)).fetchone()
        if row is None:raise M1Error('input_contract_error','record','current published version not found')
        return self.get(RecordRef(kind=kind,record_id=record_id,version=row[0]))
    def next_version(self,ref: RecordRef) -> int:
        return self.db.execute('SELECT MAX(version)+1 FROM records WHERE kind=? AND id=?',(ref.kind,ref.record_id)).fetchone()[0]
    def put(self,value: RecordVersion,expected_etag: int | None) -> None:
        self._writing();value=RecordVersion.model_validate(value)
        old=None if expected_etag is None else self.get(value.ref)
        self._check_transition(value,old)
        for dep in value.selected_record_versions:
            target=self.get(dep)
            if target.lifecycle_status!='published' and not (old and old.lifecycle_status in ('published','superseded','withdrawn')):raise M1Error('source_unapproved','dependencies','only exact currently published dependencies')
        vals=(value.lifecycle_status,value.etag,value.payload_json,canonical(value),value.ref.kind,value.ref.record_id,value.ref.version)
        with self._sql():
            if expected_etag is None:
                self.db.execute('INSERT INTO records(status,etag,payload,document,kind,id,version) VALUES (?,?,?,?,?,?,?)',vals)
            else:
                cur=self.db.execute('UPDATE records SET status=?,etag=?,payload=?,document=? WHERE kind=? AND id=? AND version=? AND etag=?',(*vals,expected_etag))
                if cur.rowcount!=1: raise M1Error('version_conflict','etag','stale revision')
            self.db.execute('DELETE FROM record_dependencies WHERE kind=? AND id=? AND version=?',(value.ref.kind,value.ref.record_id,value.ref.version))
            self.db.executemany('INSERT INTO record_dependencies VALUES (?,?,?,?,?,?)',[(value.ref.kind,value.ref.record_id,value.ref.version,d.kind,d.record_id,d.version) for d in value.selected_record_versions])

    def _check_transition(self,new,old):
        from .contracts import IDS
        def deny(message):raise M1Error('immutable_version','record',message)
        p=new.payload()
        if digest(p)!=new.content_sha256 or p.get(IDS[new.ref.kind])!=new.ref.record_id or str(p.get('project_version' if new.ref.kind=='project_record' else 'version'))!=str(new.ref.version):deny('record identity or fingerprint mismatch')
        if old is None:
            if new.lifecycle_status!='draft' or new.quality_status!='not_judged' or any(getattr(new,k) is not None for k in ('approved_by','approved_at','published_by','published_at','withdrawn_by','withdrawn_at','withdrawal_reason')):deny('new record must be an unreviewed draft')
            return
        if new.etag!=old.etag+1:deny('etag must increment once')
        action,actor,asset_root=self._action or ('direct',None,None)
        allowed={
            'direct':('draft','draft'), 'update_draft':('draft','draft'),
            'validate':('draft','validated'),'approve':('validated','validated'),
            'publish':('validated','published'),'supersede':('published','superseded')}
        pair=(old.lifecycle_status,new.lifecycle_status)
        if action.startswith('withdraw: '):
            if pair not in (('published','withdrawn'),('superseded','withdrawn')):deny('illegal withdrawal')
        elif pair!=allowed.get(action):deny('illegal or unauthorized lifecycle transition')
        if new.ref!=old.ref or new.created_at!=old.created_at or new.created_by!=old.created_by or new.supersedes_version!=old.supersedes_version:deny('immutable identity')
        if old.lifecycle_status in ('published','superseded','withdrawn'):
            allowed_changes={'lifecycle_status','etag'} | ({'withdrawn_by','withdrawn_at','withdrawal_reason'} if action.startswith('withdraw: ') else set())
            if any(getattr(new,k)!=getattr(old,k) for k in type(new).model_fields if k not in allowed_changes):deny('published content and bindings immutable')
        if action in ('direct','update_draft','validate'):
            if any(getattr(new,k)!=getattr(old,k) for k in ('approved_by','approved_at','published_by','published_at','withdrawn_by','withdrawn_at','withdrawal_reason')):deny('cannot inject approval')
            if new.quality_status not in (('not_judged','screening_only') if action=='validate' else ('not_judged',)):deny('unreviewed record cannot be formal')
        if action in ('validate','approve') and (new.payload_json!=old.payload_json or new.selected_record_versions!=old.selected_record_versions):deny('review cannot change content')
        if action=='approve':
            if actor==old.created_by or new.approved_by!=actor or not new.approved_at or new.quality_status=='formal':deny('invalid review')
        if action=='publish':
            if not old.approved_by or not old.approved_at or actor in (old.created_by,old.approved_by) or new.approved_by!=old.approved_by or new.approved_at!=old.approved_at or new.published_by!=actor or not new.published_at or new.selected_record_versions!=old.selected_record_versions:deny('publication requires persisted review')
            from .services import Module1Service
            # Reuse authoritative validation; asset verification stays service-owned.
            report=Module1Service(self,asset_root=asset_root)._validate(old)
            if report.errors:deny('publication validation failed')
            expected='formal' if report.quality_status=='not_judged' else report.quality_status
            if new.quality_status!=expected:deny('publication quality mismatch')
    def audit(self,*,at,actor,action,ref,content_sha256,detail=''):
        self._writing()
        with self._sql():self.db.execute('INSERT INTO audit(at,actor,action,reference,content_sha256,detail) VALUES (?,?,?,?,?,?)',(at,actor,action,canonical(ref),content_sha256,detail))
    def audit_rows(self):return tuple(self.db.execute('SELECT at,actor,action,reference,content_sha256,detail FROM audit ORDER BY sequence'))
    def put_bundle(self,bundle: PublicationBundle) -> None:
        self._writing();bundle=PublicationBundle.model_validate(bundle)
        from .publication import verify_publication_records
        verify_publication_records(self,bundle)
        with self._sql():
            self.db.execute('INSERT INTO bundles VALUES (?,?,?)',(bundle.bundle_id,canonical(bundle),digest(bundle)))
            self.db.executemany('INSERT INTO downstream_refs VALUES (?,?,?,?)',[(bundle.bundle_id,r.kind,r.record_id,r.version) for r in bundle.selected_record_versions])
    def get_bundle(self,bundle_id: str) -> PublicationBundle:
        row=self.db.execute('SELECT document,sha256 FROM bundles WHERE id=?',(bundle_id,)).fetchone()
        if row is None: raise M1Error('artifact_integrity_error','bundle_id','unregistered bundle')
        try:
            value=PublicationBundle.from_json(row[0])
            if digest(value)!=row[1]: raise ValueError('stored bundle fingerprint mismatch')
            return value
        except ValueError as e:raise M1Error('artifact_integrity_error','bundle',str(e)) from e
    def references(self,ref: RecordRef):
        return tuple(r[0] for r in self.db.execute('SELECT bundle_id FROM downstream_refs WHERE kind=? AND id=? AND version=? ORDER BY bundle_id',(ref.kind,ref.record_id,ref.version)))
    def put_asset(self,asset_id,relative_path,size_bytes,sha256):
        with self._sql():self.db.execute('INSERT INTO assets VALUES (?,?,?,?)',(asset_id,relative_path,size_bytes,sha256))
    def get_asset(self,asset_id):
        row=self.db.execute('SELECT relative_path,size_bytes,sha256 FROM assets WHERE id=?',(asset_id,)).fetchone()
        if row is None:raise M1Error('artifact_integrity_error','file_asset_id','asset is not registered')
        return row
