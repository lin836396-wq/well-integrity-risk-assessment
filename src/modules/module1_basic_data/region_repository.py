"""Additive SQLite region extension; ordinary v2 record schema is unchanged."""
from pathlib import Path
from contextlib import contextmanager
import sqlite3
from uuid import uuid4
from pydantic import TypeAdapter
from .repositories import SQLiteRepository, M1Error
from .contracts import canonical, digest, parse_json, Version, Text
from .region_contracts import RegionAggregate

TABLES=('region_aggregates','region_members','region_edges')

def region_extension_available(path: str | Path) -> bool:
    """Read-only capability query; does not migrate or create a database."""
    repo=SQLiteRepository(path,readonly=True)
    try: return bool(repo.db.execute("SELECT 1 FROM sqlite_master WHERE name='region_extension'").fetchone())
    finally: repo.close()

DDL=(
    'CREATE TABLE region_extension(version INTEGER PRIMARY KEY CHECK(version=1))',
    'INSERT INTO region_extension VALUES(1)',
    '''CREATE TABLE region_aggregates(id TEXT NOT NULL,version INTEGER NOT NULL,owner TEXT NOT NULL,state TEXT NOT NULL,
    etag INTEGER NOT NULL,document TEXT NOT NULL,sha256 TEXT NOT NULL,PRIMARY KEY(id,version))''',
    '''CREATE TABLE region_members(aggregate_id TEXT NOT NULL,revision INTEGER NOT NULL,kind TEXT NOT NULL,id TEXT NOT NULL,
    document TEXT NOT NULL,PRIMARY KEY(aggregate_id,revision,kind,id),UNIQUE(kind,id,revision),
    FOREIGN KEY(aggregate_id,revision) REFERENCES region_aggregates(id,version))''',
    '''CREATE TABLE region_edges(aggregate_id TEXT NOT NULL,revision INTEGER NOT NULL,kind TEXT NOT NULL,id TEXT NOT NULL,
    target_kind TEXT NOT NULL,target_id TEXT NOT NULL,PRIMARY KEY(aggregate_id,revision,kind,id,target_kind,target_id),
    FOREIGN KEY(aggregate_id,revision,kind,id) REFERENCES region_members(aggregate_id,revision,kind,id),
    FOREIGN KEY(aggregate_id,revision,target_kind,target_id) REFERENCES region_members(aggregate_id,revision,kind,id))''',
    '''CREATE TRIGGER region_immutable BEFORE UPDATE ON region_aggregates
    WHEN OLD.state IN ('published','superseded','withdrawn','approved') AND
    (NEW.document!=OLD.document AND NOT (m1_region_transition()=1))
    BEGIN SELECT RAISE(ABORT,'immutable aggregate'); END''',
    '''CREATE TRIGGER region_no_delete BEFORE DELETE ON region_aggregates
    BEGIN SELECT RAISE(ABORT,'aggregate versions cannot be deleted'); END''',
)

def migrate_region_extension(path: str | Path) -> Path | None:
    """Backup and atomic additive migration; never touches existing records.

    A uniquely named SQLite backup is the recovery path. No archived DB is
    migrated implicitly: callers must deliberately open the editable DB here.
    """
    path=Path(path).resolve()
    # Let the frozen repository perform its own v1/v2 checks, not bypass them.
    base=SQLiteRepository(path); base.close()
    db=sqlite3.connect(path,isolation_level=None)
    try:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='region_extension'").fetchone():
            if db.execute('SELECT version FROM region_extension').fetchall()!=[(1,)]: raise M1Error('migration_error','region_extension','扩展版本不支持')
            expected=set(TABLES)|{'region_extension'}
            names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not expected<=names: raise M1Error('migration_error','region_extension','扩展表缺失')
            return None
        backup=path.with_name(path.name+'.pre_region_'+uuid4().hex+'.sqlite')
        with sqlite3.connect(backup) as target: db.backup(target)
        db.execute('BEGIN IMMEDIATE')
        try:
            for sql in DDL: db.execute(sql)
            for table in TABLES:
                for action in ('INSERT','UPDATE','DELETE'):
                    db.execute(f'''CREATE TRIGGER guard_{table}_{action.lower()} BEFORE {action} ON {table}
                    WHEN m1_region_write()!=1 BEGIN SELECT RAISE(ABORT,'region service required'); END''')
            db.commit()
        except BaseException:
            db.rollback(); raise
        return backup
    finally: db.close()

class RegionRepository(SQLiteRepository):
    def __init__(self,path,*,readonly=False):
        if not readonly:
            migrate_region_extension(path)
            migrate_save_operations(path)
        super().__init__(path,readonly=readonly)
        self.connection=self.db
        self._region_access=0; self._region_transition=0
        self.connection.create_function('m1_region_write',0,lambda:self._region_access)
        self.connection.create_function('m1_region_transition',0,lambda:self._region_transition)
        required={f'guard_{t}_{a}' for t in TABLES for a in ('insert','update','delete')}|{'region_immutable','region_no_delete'}
        found={r[0] for r in self.connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        if not required<=found: self.close(); raise M1Error('migration_error','region_extension','区域扩展保护约束缺失')

    def save_operation(self, request_id):
        """Immutable commit receipt; legacy read-only databases have no receipts."""
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name='region_save_operations'").fetchone():
            return None
        return self.db.execute('SELECT owner,request_sha256,document,sha256 FROM region_save_operations WHERE request_id=?',(request_id,)).fetchone()

    def reserve_save_request(self,owner,slot,input_sha256,*,new_request=False):
        """Persist the active form's id in SQLite, before calling save.

        Call only inside the service's write transaction. It is operation state,
        not an independently stored business object.
        """
        if not self._depth: raise M1Error('transaction_required','区域','请求登记必须在事务内')
        row=self.db.execute('SELECT request_id,input_sha256 FROM region_save_intents WHERE owner=? AND slot=?',(owner,slot)).fetchone()
        if row and row[1]==input_sha256 and not new_request: return row[0]
        if row:
            committed=self.save_operation(row[0])
            if committed:
                a=RegionAggregate.model_validate(parse_json(committed[2]))
                if committed[0]!=owner or digest(a)!=committed[3]:
                    raise M1Error('save_status_unconfirmed','区域','上次保存状态待确认')
                self.aggregate(owner,a.aggregate_id,a.version)
        request_id=uuid4().hex
        self._region_access+=1
        try:
            self.db.execute('INSERT INTO region_save_intents VALUES(?,?,?,?) ON CONFLICT(owner,slot) DO UPDATE SET request_id=excluded.request_id,input_sha256=excluded.input_sha256',
                (owner,slot,request_id,input_sha256))
        finally: self._region_access-=1
        return request_id

    def _store_save_operation(self, request_id, request_sha256, aggregate):
        if not self._depth: raise M1Error('transaction_required','region','保存登记必须与区域一起提交')
        self._region_access+=1
        try:
            self.db.execute('INSERT INTO region_save_operations VALUES(?,?,?,?,?,?,?)',
                (request_id,aggregate.owner_project_id,request_sha256,aggregate.aggregate_id,aggregate.version,canonical(aggregate),digest(aggregate)))
        finally: self._region_access-=1

    def aggregate(self,owner: str,aid: str,version: int) -> RegionAggregate:
        TypeAdapter(Text).validate_python(owner); TypeAdapter(Text).validate_python(aid); TypeAdapter(Version).validate_python(version)
        row=self.connection.execute('SELECT document,sha256,owner,state,etag FROM region_aggregates WHERE id=? AND version=?',(aid,version)).fetchone()
        if not row or row[2]!=owner: raise M1Error('aggregate_not_found','region','当前项目不存在该区域版本')
        a=RegionAggregate.model_validate(parse_json(row[0]))
        if digest(a)!=row[1] or (a.aggregate_id,a.version,a.owner_project_id,a.state,a.etag)!=(aid,version,*row[2:]): raise M1Error('artifact_integrity_error','region','区域内容与索引不一致')
        members=self.connection.execute('SELECT document FROM region_members WHERE aggregate_id=? AND revision=? ORDER BY kind,id',(aid,version)).fetchall()
        if sorted(r[0] for r in members)!=sorted(canonical(r) for r in a.members): raise M1Error('artifact_integrity_error','members','区域内部对象不一致')
        edges=set(self.connection.execute('SELECT kind,id,target_kind,target_id FROM region_edges WHERE aggregate_id=? AND revision=?',(aid,version)))
        expected={(r.ref.kind,r.ref.record_id,d.kind,d.record_id) for r in a.members for d in r.selected_record_versions}
        if edges!=expected: raise M1Error('artifact_integrity_error','dependencies','区域内部依赖不一致')
        return a

    def list_aggregates(self,owner):
        return tuple(self.aggregate(owner,*r) for r in self.connection.execute('SELECT id,MAX(version) FROM region_aggregates WHERE owner=? GROUP BY id ORDER BY id',(owner,)))

    def _store_aggregate(self,a: RegionAggregate,old: RegionAggregate | None,*,transition=False):
        a=RegionAggregate.model_validate(a)
        if not self._depth: raise M1Error('transaction_required','region','区域写入必须在事务内')
        if old:
            current=self.aggregate(old.owner_project_id,old.aggregate_id,old.version)
            if current!=old or a.etag!=old.etag+1: raise M1Error('version_conflict','region','区域已被其他操作修改')
            if (a.aggregate_id,a.version,a.owner_project_id)!=(old.aggregate_id,old.version,old.owner_project_id): raise M1Error('identity_mismatch','region','区域身份不可改变')
            if not transition and old.state!='draft': raise M1Error('lifecycle_error','region','仅草稿可编辑；请创建新版本')
        self._region_access+=1; self._region_transition+=int(transition)
        try:
            values=(a.owner_project_id,a.state,a.etag,canonical(a),digest(a),a.aggregate_id,a.version)
            if old: self.connection.execute('UPDATE region_aggregates SET owner=?,state=?,etag=?,document=?,sha256=? WHERE id=? AND version=?',values)
            else: self.connection.execute('INSERT INTO region_aggregates(owner,state,etag,document,sha256,id,version) VALUES(?,?,?,?,?,?,?)',values)
            self.connection.execute('DELETE FROM region_edges WHERE aggregate_id=? AND revision=?',(a.aggregate_id,a.version))
            self.connection.execute('DELETE FROM region_members WHERE aggregate_id=? AND revision=?',(a.aggregate_id,a.version))
            for r in a.members:
                self.connection.execute('INSERT INTO region_members VALUES(?,?,?,?,?)',(a.aggregate_id,a.version,r.ref.kind,r.ref.record_id,canonical(r)))
            for r in a.members:
                for d in r.selected_record_versions:
                    self.connection.execute('INSERT INTO region_edges VALUES(?,?,?,?,?,?)',(a.aggregate_id,a.version,r.ref.kind,r.ref.record_id,d.kind,d.record_id))
        finally:
            self._region_access-=1; self._region_transition-=int(transition)


def migrate_save_operations(path: str | Path) -> None:
    """v0.1.1 additive, atomic migration. Existing business rows are untouched."""
    path=Path(path).resolve()
    with sqlite3.connect(path,isolation_level=None) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='region_save_operations'").fetchone():
            expected={'region_save_insert','region_save_update','region_save_delete'}|{f'region_intent_{a}' for a in ('insert','update','delete')}
            found={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
            if not expected<=found: raise M1Error('migration_error','region_save_operations','保存登记保护缺失')
            return
        with sqlite3.connect(path.with_name(path.name+'.pre_save_operations_'+uuid4().hex+'.sqlite')) as backup:
            db.backup(backup)
        db.execute('BEGIN IMMEDIATE')
        try:
            # Recheck after acquiring the write lock (simultaneous first open).
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='region_save_operations'").fetchone():
                db.execute('''CREATE TABLE region_save_operations(request_id TEXT PRIMARY KEY,owner TEXT NOT NULL,
                    request_sha256 TEXT NOT NULL,aggregate_id TEXT NOT NULL,version INTEGER NOT NULL,
                    document TEXT NOT NULL,sha256 TEXT NOT NULL,
                    FOREIGN KEY(aggregate_id,version) REFERENCES region_aggregates(id,version))''')
                db.execute("CREATE TRIGGER region_save_insert BEFORE INSERT ON region_save_operations WHEN m1_region_write()!=1 BEGIN SELECT RAISE(ABORT,'region service required'); END")
                for action in ('UPDATE','DELETE'):
                    db.execute(f"CREATE TRIGGER region_save_{action.lower()} BEFORE {action} ON region_save_operations BEGIN SELECT RAISE(ABORT,'save receipt immutable'); END")
                db.execute('''CREATE TABLE region_save_intents(owner TEXT NOT NULL,slot TEXT NOT NULL,
                    request_id TEXT NOT NULL UNIQUE,input_sha256 TEXT NOT NULL,PRIMARY KEY(owner,slot))''')
                for action in ('INSERT','UPDATE','DELETE'):
                    db.execute(f"CREATE TRIGGER region_intent_{action.lower()} BEFORE {action} ON region_save_intents WHEN m1_region_write()!=1 BEGIN SELECT RAISE(ABORT,'region service required'); END")
            db.commit()
        except BaseException:
            db.rollback(); raise
