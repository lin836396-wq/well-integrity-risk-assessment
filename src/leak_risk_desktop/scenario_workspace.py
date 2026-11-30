"""P1-1 v0.1: append-only M2 editing and projection, never model execution.

UI envelopes reference native scenario/input files. They do not change any M1,
M2, M3 or P0 schema. A publication reference is reverified at every consumption.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from modules.module2_scenario import Module2ApplicationService, Module2Scenario
from modules.module2_scenario.scenario import STEADY, TRANSIENT, DEGADIS, plain
from .workspace import Record, Text, ArtifactRef, PublicationRef, WorkspaceSession, WorkspaceError, digest
from .publications import verify_publication

APP = Module2ApplicationService()
MODES = (STEADY, TRANSIENT, DEGADIS)

def fail(code: str, field: str, message: str) -> None:
    raise WorkspaceError(code, field, message)

def loads(text: str) -> Any:
    """Reject duplicate keys and non-JSON numerical constants at the UI boundary."""
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result: raise ValueError(f'重复字段：{k}')
            result[k] = v
        return result
    def bad(value): raise ValueError(f'非法JSON数值：{value}')
    return json.loads(text, object_pairs_hook=pairs, parse_constant=bad)

def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)

def same_input(left: Any, right: Any) -> bool:
    """Compare editable values without treating JSON booleans as numbers.

    Integer/float equivalence remains intentional; this is not strict-type
    equality. Invalid drafts must survive collection for the existing validator.
    """
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same_input(left[k], right[k]) for k in left)
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(same_input(a, b) for a, b in zip(left, right))
    return left == right

class ScenarioDocument(Record):
    """One immutable editing revision. Execution settings are never in the input."""
    schema_version: Literal['ui_m2_scenario_v1.0'] = 'ui_m2_scenario_v1.0'
    workspace_id: Text
    scenario_json: Text
    execution_configuration_json: Text = 'null'
    # Optional presentation-only trace. Never projected into a model snapshot.
    model_advice_json: Text = 'null'
    # Optional UI association/choice only, never projected into solver parameters.
    composition_selection_json: Text = 'null'
    publication: PublicationRef | None = None

    @property
    def scenario(self) -> Module2Scenario:
        return Module2Scenario.model_validate(loads(self.scenario_json))

    @property
    def execution_configuration(self) -> Any:
        return loads(self.execution_configuration_json)

class SavedItem(Record):
    schema_version: Literal['ui_m2_saved_item_v1.0'] = 'ui_m2_saved_item_v1.0'
    kind: Literal['scenario', 'snapshot']
    document: ScenarioDocument
    native: ArtifactRef
    validation_json: Text
    # Older immutable references did not record when the calculation input was
    # prepared.  Keep them readable and never mislabel validated_at as creation
    # time; registration order remains the authoritative tie-breaker for them.
    prepared_at: datetime | None = None

@dataclass(frozen=True)
class CurrentScenarioInput:
    """Daily calculation choice for one stable scenario identity.

    The latest saved scenario revision is authoritative.  ``snapshot_ref`` is
    populated only when the last registered snapshot of that exact revision is
    readable and bound to the same scenario.  Historical snapshots remain in
    the workspace but are deliberately not exposed as separate daily choices.
    """
    scenario_id: str
    scenario_name: str
    calculation_mode: str
    current_version: int
    snapshot_ref: ArtifactRef | None
    snapshot_id: str | None
    prepared_at: datetime | None
    registration_order: int | None
    issue: str
    saved_registration_order: int

@dataclass(frozen=True)
class Check:
    status: str
    report: dict[str, Any]
    boundary_errors: tuple[str, ...]
    execution_status: str

    @property
    def can_snapshot(self) -> bool:
        return self.status == 'ready'

class ScenarioWorkspace:
    """No cached eligibility; explicit M1 adoption and model-specific drafts."""
    def __init__(self, session: WorkspaceSession):
        self.session = session

    def _workspace(self, doc: ScenarioDocument | None = None, *, write=False):
        w = self.session.document
        if w is None: fail('no_project', 'workspace', '请先创建或打开项目')
        if write and self.session.readonly: fail('workspace_readonly', 'workspace', '只读项目不可保存场景')
        if doc is not None:
            doc = ScenarioDocument.model_validate(doc.model_dump())
            if doc.workspace_id != w.workspace_id: fail('scenario_project_mismatch', 'workspace_id', '场景不属于当前项目')
            doc.scenario  # defensively parse, including mode/parameter-type validation
            doc.execution_configuration
        return w

    def new(self, mode: str, name: str = '') -> ScenarioDocument:
        w = self._workspace(write=True)
        scenario = Module2Scenario(calculation_mode=mode, scenario_name=name, model_parameters={'values': {}})
        return ScenarioDocument(workspace_id=w.workspace_id, scenario_json=scenario.to_json())

    def edit(self, doc: ScenarioDocument, *, parameters: dict | None = None,
             name: str | None = None, description: str | None = None,
             wind_input_mode: str | None = None, wind_rose: Any = None,
             upstream_records: Any = ...,
             execution_configuration: Any = ... ) -> ScenarioDocument:
        self._workspace(doc, write=True)
        old = doc.scenario
        values = plain(old.model_parameters.values) if parameters is None else dict(parameters)
        updates = {}
        if name is not None: updates['scenario_name'] = name
        if description is not None: updates['scenario_description'] = description
        if wind_input_mode is not None: updates.update(wind_input_mode=wind_input_mode, wind_rose=wind_rose)
        if upstream_records is not ...:
            updates['upstream_records'] = upstream_records
        # Confirmation cannot be pasted into model fields. The per-warning action is
        # the only editing path that sets it, and every physical edit clears it.
        physical = {k:v for k,v in values.items() if k not in ('confirmed_warning_codes','regime_assessment')}
        before = {k:v for k,v in plain(old.model_parameters.values).items() if k not in ('confirmed_warning_codes','regime_assessment')}
        changed = not same_input(physical, before) or any(
            not same_input(plain(getattr(old, k)), plain(v))
            for k, v in updates.items()
            if k in ('wind_input_mode', 'wind_rose', 'upstream_records')
        )
        if changed:
            if old.calculation_mode != DEGADIS: values['confirmed_warning_codes'] = []
            if old.calculation_mode == TRANSIENT: values.pop('regime_assessment', None)
        elif old.calculation_mode != DEGADIS:
            values['confirmed_warning_codes'] = list(old.model_parameters.values.get('confirmed_warning_codes', ()))
        config = doc.execution_configuration if execution_configuration is ... else execution_configuration
        config_text = dumps(config)
        if not same_input(config, doc.execution_configuration):
            records = [
                plain(r) for r in updates.get('upstream_records', old.upstream_records)
                if r.get('source_type') != 'ui_execution_configuration'
            ]
            records.append({'source_type':'ui_execution_configuration','sha256':digest(config_text.encode('utf-8'))})
            updates['upstream_records'] = records
            if old.calculation_mode != DEGADIS: values['confirmed_warning_codes'] = []
        # Form collection is also used for checking and preparing saved input.
        # Do not create an audit edit (updated_at) when nothing actually changed.
        if (same_input(values, plain(old.model_parameters.values))
                and all(same_input(plain(getattr(old, key)), plain(value)) for key, value in updates.items())
                and same_input(config, doc.execution_configuration)):
            return doc
        new = old.revise(model_parameters={'values':values}, **updates)
        # The frozen revise implementation uses Python equality. A bool/number
        # collision still needs its own invalid draft revision, never the saved
        # legal revision's identity. Do not change the frozen model or its format.
        if changed and new.scenario_version == old.scenario_version:
            new = Module2Scenario.model_validate({**new.model_dump(), 'scenario_version':old.scenario_version+1})
        return doc.model_copy(update={'scenario_json':new.to_json(), 'execution_configuration_json':config_text})

    def copy(self, doc: ScenarioDocument) -> ScenarioDocument:
        self._workspace(doc, write=True)
        old = doc.scenario
        values = plain(old.model_parameters.values)
        if old.calculation_mode != DEGADIS: values['confirmed_warning_codes'] = []
        new = Module2Scenario(scenario_name=str(old.scenario_name or '')+'（副本）',
            scenario_description=old.scenario_description, calculation_mode=old.calculation_mode,
            model_parameters={'values':values}, wind_input_mode=old.wind_input_mode,
            wind_rose=plain(old.wind_rose), upstream_records=plain(old.upstream_records))
        return doc.model_copy(update={'scenario_json':new.to_json()})

    def _project(self, doc: ScenarioDocument, reference: PublicationRef) -> Module2Scenario:
        w = self._workspace(doc)
        if reference not in w.publications: fail('publication_not_registered','publication','当前项目未登记此发布引用')
        verify_publication(w, reference=reference)
        from modules.module1_basic_data import apply_published_context
        from modules.module1_basic_data.repositories import SQLiteRepository
        from modules.module1_basic_data.services import Module1Service
        repo = SQLiteRepository(w.m1_database, readonly=True)
        try:
            service = Module1Service(repo, asset_root=w.asset_root)
            bundle = Path(reference.bundle_file).read_text(encoding='utf-8') if reference.bundle_file else repo.get_bundle(reference.bundle_id)
            return apply_published_context(service, bundle, doc.scenario)
        finally: repo.close()

    def adopt_selected(self, doc: ScenarioDocument) -> ScenarioDocument:
        w = self._workspace(doc, write=True)
        reference = next((r for r in w.publications if r.bundle_id == w.selected_bundle_id), None)
        if reference is None: fail('publication_required','publication','请选择P0已登记且正式核验的发布版本')
        new = self._project(doc, reference)
        values = plain(new.model_parameters.values)
        if new.calculation_mode != DEGADIS:
            values['confirmed_warning_codes'] = []
        new = new.revise(model_parameters={'values':values})
        return doc.model_copy(update={'scenario_json':new.to_json(), 'publication':reference})

    def _source_check(self, doc: ScenarioDocument) -> None:
        self._workspace(doc)
        s = doc.scenario
        if s.calculation_mode == DEGADIS:
            # Ordinary heavy-gas scenes preserve the same M1 region and gas
            # provenance as the scene from which the model was selected.
            # Legacy diagnostic cases have no publication and remain readable.
            return
        if doc.publication is None: fail('publication_required','publication','普通高斯场景需显式采用M1正式发布包；草稿可保存')
        projected = self._project(doc, doc.publication)
        # Gas and coordinate facts remain the adopted publication, not editable
        # aliases. Source location/surface are defaults; final adopted values may
        # be deliberately changed by the user and remain in the versioned scenario.
        for key in ('coordinate_system','components','gas_mixture_id','gas_mixture_version','source_data_versions'):
            if plain(s.model_parameters.values.get(key)) != plain(projected.model_parameters.values.get(key)):
                fail('adopted_source_mismatch',key,'采用值与发布源不一致，请显式重新采用发布版本')
        originals = [plain(r) for r in s.upstream_records if r.get('source_type') == 'm1_publication']
        if originals != plain(projected.upstream_records):
            fail('publication_binding_mismatch','upstream_records','场景内发布包绑定不一致')

    def validate(self, doc: ScenarioDocument) -> Check:
        self._workspace(doc)
        report = APP.validate(doc.scenario).as_dict()
        errors = []
        try: self._source_check(doc)
        except (ValueError, OSError) as exc: errors.append(str(exc))
        execution = 'not_configured'
        ordinary_heavy = doc.scenario.calculation_mode == DEGADIS and not doc.scenario.model_parameters.values.get("diagnostic_only")
        if doc.execution_configuration is not None or doc.scenario.calculation_mode == STEADY or ordinary_heavy:
            try:
                options = APP.create_execution_options(doc.scenario, doc.execution_configuration)
                if ordinary_heavy:
                    from modules.module3_dispersion.degadis.executable_locator import locate_official_executables
                    locate_official_executables(options.executable_directory)
                    if not all(Path(path).is_file() for path in (options.er1_path, options.er2_path)):
                        raise ValueError("缺少便携版 DEGADIS 控制文件，请检查软件包。")
                execution = 'validated_not_executed'
            except (ValueError, TypeError) as exc:
                errors.append('execution_options: '+str(exc));execution = 'invalid'
        return Check('ready' if report['can_snapshot'] and not errors else 'draft', report, tuple(errors), execution)

    def confirm(self, doc: ScenarioDocument, code: str, confirmed: bool) -> ScenarioDocument:
        self._workspace(doc, write=True)
        if type(confirmed) is not bool: raise TypeError('confirmed must be bool')
        s = doc.scenario;report = APP.validate(s).as_dict()
        allowed = {x['code'] for x in report['warnings'] if x['requires_confirmation']}
        if code not in allowed: fail('warning_not_current','confirmed_warning_codes','只能逐条确认当前版本实际触发的警告')
        codes = set(s.model_parameters.values.get('confirmed_warning_codes', ()))
        if confirmed: codes.add(code)
        else: codes.discard(code)
        new = s.revise(parameter_updates={'confirmed_warning_codes':sorted(codes)})
        return doc.model_copy(update={'scenario_json':new.to_json()})

    def _envelope(self, ref: ArtifactRef) -> SavedItem:
        """Verify and resolve an outer M2 reference without reading its native payload."""
        from .project_paths import checked_file
        raw = checked_file(ref.path, label='场景引用文件').read_bytes()
        if digest(raw) != ref.sha256: fail('scenario_fingerprint_changed','path',ref.path)
        item = SavedItem.model_validate(loads(raw.decode('utf-8')))
        self._workspace(item.document)
        from .project_paths import native_scenario_path
        native_path = native_scenario_path(ref.path, item)
        if (ref.artifact_id != 'ui-m2-'+item.native.artifact_id or
                ref.version != item.native.version or ref.version != str(item.document.scenario.scenario_version)):
            fail('scenario_binding_mismatch','reference','场景编号或版本与登记信息不一致')
        item = item.model_copy(update={'native': item.native.model_copy(update={'path': str(native_path)})})
        return item

    def _read(self, ref: ArtifactRef) -> SavedItem:
        item = self._envelope(ref)
        if item.document.publication is not None:
            pub = item.document.publication
            matches = [r for r in self.session.document.publications if r.bundle_id == pub.bundle_id]
            if len(matches) != 1 or any(getattr(matches[0], key) != getattr(pub, key) for key in ('project_id','project_version','payload_sha256')):
                fail('publication_binding_mismatch','publication','场景采用资料与当前项目登记的版本或内容不一致')
            item = item.model_copy(update={'document':item.document.model_copy(update={'publication':matches[0]})})
        native = Path(item.native.path).read_bytes()
        if digest(native) != item.native.sha256: fail('native_fingerprint_changed','path',item.native.path)
        if item.kind == 'scenario' and APP.load(item.native.path).to_json() != item.document.scenario.to_json():
            fail('scenario_binding_mismatch','scenario_json','原生场景与外层引用不一致')
        if item.kind == 'snapshot':
            from contracts.m3_input import M3InputSnapshot
            from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
            s=item.document.scenario;data=loads(native.decode('utf-8'))
            if s.calculation_mode == STEADY: M3InputSnapshot.model_validate(data)
            elif s.calculation_mode == TRANSIENT: GaussianTransientPlumeInputSnapshot.model_validate(data)
            else:
                candidate=Module2Scenario(calculation_mode=DEGADIS,scenario_name=s.scenario_name,model_parameters={'values':data})
                APP.create_snapshot(candidate)
            kwargs={} if s.calculation_mode==DEGADIS else dict(snapshot_id=data['snapshot_id'],validated_at=datetime.fromisoformat(data['validated_at']))
            expected,_=APP.create_snapshot(s,**kwargs)
            expected=expected.to_dict() if s.calculation_mode==DEGADIS else expected.model_dump(mode='json')
            if s.calculation_mode == STEADY:
                # V210 adds optional source facts so a Gaussian scene can be
                # switched to DEGADIS without duplicate entry.  Historical
                # immutable snapshots legitimately omit those keys; missing
                # is equivalent only to a current computed value of None.
                for key in ('release_area_m2','release_diameter_m','gas_temperature_k',
                            'release_duration_s','surface_roughness_length_m'):
                    if key not in data and expected.get(key) is None:
                        expected.pop(key,None)
            if loads(dumps(expected)) != data: fail('snapshot_binding_mismatch','native','快照与保存时场景参数不一致')
        return item

    def scenario_id_for_reference(self, ref: ArtifactRef) -> str:
        """Return the stable scenario identity represented by any registered M2 ref."""
        if ref not in self._workspace().scenario_refs:
            fail('unregistered_scenario','reference','场景引用未登记在本项目')
        return self._envelope(ref).document.scenario.scenario_id

    def current_calculation_inputs(self) -> tuple[CurrentScenarioInput, ...]:
        """Return one current calculation choice per stable ``scenario_id``.

        Current saved scenario revisions, rather than historical snapshot
        versions, drive the query.  Within the current revision the workspace's
        append-only registration order selects the last generated snapshot.
        A damaged last snapshot is reported and never replaced by an older one.
        """
        workspace = self._workspace()
        grouped: dict[str, list[tuple[int, ArtifactRef, SavedItem]]] = {}
        for order, ref in enumerate(workspace.scenario_refs):
            if not ref.artifact_id.startswith('ui-m2-'):
                continue
            try:
                item = self._envelope(ref)
            except (ValueError, TypeError, OSError) as exc:
                # An unreadable outer envelope cannot be assigned safely to a
                # scenario.  Continuing could silently resurrect an older ref.
                fail('history_unverifiable', 'scenario_refs',
                     f'{ref.artifact_id} 无法识别：{exc}')
            scenario = item.document.scenario
            grouped.setdefault(scenario.scenario_id, []).append((order, ref, item))

        records: list[CurrentScenarioInput] = []
        for scenario_id, rows in grouped.items():
            saved = [row for row in rows if row[2].kind == 'scenario']
            if not saved:
                latest_order, _, latest_item = max(rows, key=lambda row: row[0])
                scenario = latest_item.document.scenario
                records.append(CurrentScenarioInput(
                    scenario_id=scenario_id,
                    scenario_name=scenario.scenario_name or '未命名场景',
                    calculation_mode=scenario.calculation_mode,
                    current_version=scenario.scenario_version,
                    snapshot_ref=None, snapshot_id=None, prepared_at=None,
                    registration_order=None,
                    issue='该场景只有历史计算输入，缺少当前已保存场景版本；请到泄漏场景设置重新保存并准备计算输入。',
                    saved_registration_order=latest_order,
                ))
                continue

            saved_order, saved_ref, saved_header = max(
                saved,
                key=lambda row: (row[2].document.scenario.scenario_version, row[0]),
            )
            scenario = saved_header.document.scenario
            try:
                saved_item = self._read(saved_ref)
                scenario = saved_item.document.scenario
            except (ValueError, TypeError, OSError) as exc:
                records.append(CurrentScenarioInput(
                    scenario_id=scenario_id,
                    scenario_name=scenario.scenario_name or '未命名场景',
                    calculation_mode=scenario.calculation_mode,
                    current_version=scenario.scenario_version,
                    snapshot_ref=None, snapshot_id=None, prepared_at=None,
                    registration_order=None,
                    issue=f'当前第{scenario.scenario_version}次保存无法读取：{exc}',
                    saved_registration_order=saved_order,
                ))
                continue

            candidates = [
                row for row in rows
                if row[2].kind == 'snapshot'
                and row[2].document.scenario.scenario_version == scenario.scenario_version
            ]
            if not candidates:
                records.append(CurrentScenarioInput(
                    scenario_id=scenario_id,
                    scenario_name=scenario.scenario_name or '未命名场景',
                    calculation_mode=scenario.calculation_mode,
                    current_version=scenario.scenario_version,
                    snapshot_ref=None, snapshot_id=None, prepared_at=None,
                    registration_order=None,
                    issue=(f'当前第{scenario.scenario_version}次保存尚未准备计算输入；'
                           '请到“泄漏场景设置”执行检查并准备计算输入。'),
                    saved_registration_order=saved_order,
                ))
                continue

            snapshot_order, snapshot_ref, snapshot_header = max(candidates, key=lambda row: row[0])
            try:
                snapshot = self._read(snapshot_ref)
                native = loads(Path(snapshot.native.path).read_text(encoding='utf-8'))
                snapshot_id = native.get('snapshot_id') if isinstance(native, dict) else None
                if snapshot.document.scenario.scenario_id != scenario_id:
                    fail('scenario_binding_mismatch', 'scenario_id', '计算输入与当前场景身份不一致')
                if snapshot.document.scenario.scenario_version != scenario.scenario_version:
                    fail('scenario_binding_mismatch', 'scenario_version', '计算输入与当前保存版本不一致')
                if snapshot.document.scenario.calculation_mode != scenario.calculation_mode:
                    fail('scenario_binding_mismatch', 'calculation_mode', '计算输入与当前场景模型不一致')
                records.append(CurrentScenarioInput(
                    scenario_id=scenario_id,
                    scenario_name=scenario.scenario_name or '未命名场景',
                    calculation_mode=scenario.calculation_mode,
                    current_version=scenario.scenario_version,
                    snapshot_ref=snapshot_ref,
                    snapshot_id=str(snapshot_id or snapshot.native.artifact_id),
                    prepared_at=snapshot.prepared_at,
                    registration_order=snapshot_order,
                    issue='',
                    saved_registration_order=saved_order,
                ))
            except (ValueError, TypeError, OSError) as exc:
                records.append(CurrentScenarioInput(
                    scenario_id=scenario_id,
                    scenario_name=scenario.scenario_name or '未命名场景',
                    calculation_mode=scenario.calculation_mode,
                    current_version=scenario.scenario_version,
                    snapshot_ref=None,
                    snapshot_id=snapshot_header.native.artifact_id,
                    prepared_at=snapshot_header.prepared_at,
                    registration_order=snapshot_order,
                    issue=(f'当前第{scenario.scenario_version}次保存的最新计算输入损坏或无法读取：{exc}；'
                           '未回退到历史版本，请到“泄漏场景设置”重新准备计算输入。'),
                    saved_registration_order=saved_order,
                ))

        return tuple(sorted(records, key=lambda record: record.saved_registration_order, reverse=True))

    def items(self) -> list[tuple[ArtifactRef, SavedItem | None, str]]:
        w=self._workspace();result=[]
        for ref in w.scenario_refs:
            if not ref.artifact_id.startswith('ui-m2-'): continue
            try: result.append((ref,self._read(ref),''))
            except (ValueError,TypeError,OSError) as exc: result.append((ref,None,str(exc)))
        return result

    def load(self, ref: ArtifactRef) -> SavedItem:
        if ref not in self._workspace().scenario_refs: fail('unregistered_scenario','reference','场景引用未登记在本项目')
        return self._read(ref)

    def persist(self, doc: ScenarioDocument, *, snapshot=False) -> ArtifactRef:
        self._workspace(doc, write=True)
        if self.session.path is None: fail('workspace_path_required','workspace','先保存项目工作区，再保存场景')
        s=doc.scenario
        for _, old, error in self.items():
            if error: fail('history_unverifiable','scenario_refs',error)
            if old.document.scenario.scenario_id==s.scenario_id:
                prior=old.document.scenario
                if prior.scenario_version > s.scenario_version:
                    fail('historical_revision','scenario_version','不能保存旧分支；请打开最新修订或复制为新场景')
                if prior.scenario_version==s.scenario_version and any(not same_input(plain(getattr(prior,k)),plain(getattr(s,k))) for k in ('calculation_mode','model_parameters','wind_input_mode','wind_rose','upstream_records')):
                    fail(
                        'version_conflict', 'scenario_version',
                        '当前修改来自较早保存版本，生成的修订号已被占用；请打开该场景的最新保存版本后再修改'
                    )
        check=self.validate(doc)
        model_input=None
        if snapshot:
            if not check.can_snapshot: fail('snapshot_blocked','validation',dumps(asdict(check)))
            model_input,_=APP.create_snapshot(s)
        # New immutable filenames; never overwrite an old native scenario/snapshot.
        folder=self.session.path.parent/(self.session.path.stem+'.scenarios')
        folder.mkdir(exist_ok=True)
        token=uuid4().hex;kind='snapshot' if snapshot else 'scenario'
        native=folder/(token+'.'+kind+'.json')
        if snapshot:
            data=model_input.to_dict() if s.calculation_mode==DEGADIS else model_input.model_dump(mode='json')
            with native.open('x',encoding='utf-8') as stream: stream.write(dumps(data));stream.flush();os.fsync(stream.fileno())
        else:
            # Reserve path before invoking the frozen M2 writer; unique token is
            # private to this save, never a caller-selected historical filename.
            with native.open('x',encoding='utf-8'): pass
            APP.save(s,native)
            if APP.load(native).to_json()!=s.to_json(): fail('scenario_readback','path','场景保存回读不同')
        nr=ArtifactRef(artifact_id=token,path=native.name,version=str(s.scenario_version),sha256=digest(native.read_bytes()))
        item=SavedItem(kind=kind,document=doc,native=nr,validation_json=dumps(asdict(check)),
                       prepared_at=datetime.now(timezone.utc) if snapshot else None)
        path=folder/(token+'.reference.json')
        with path.open('x',encoding='utf-8') as stream:stream.write(item.model_dump_json(indent=2));stream.flush();os.fsync(stream.fileno())
        ref=ArtifactRef(artifact_id='ui-m2-'+token,path=str(path),version=str(s.scenario_version),sha256=digest(path.read_bytes()))
        self._read(ref)
        previous=self.session.document
        try:
            self.session.revise(scenario_refs=(*previous.scenario_refs,ref));self.session.save()
        except (OSError,ValueError):
            self.session.document=previous;self.session.state='save_failed'
            raise  # unindexed new files may remain; never claim they were saved
        return ref

    def unregister_scenario(self, scenario_id: str) -> tuple[ArtifactRef, ...]:
        """Remove one scenario's registered revisions without deleting audit files.

        Calculation runs are stored independently by the caller and are never
        removed here.  Keeping the immutable files makes an accidental project
        selection reversible at the filesystem/audit level while the saved
        project correctly stops listing the deleted scenario.
        """
        workspace = self._workspace(write=True)
        if not isinstance(scenario_id, str) or not scenario_id.strip():
            fail('scenario_required', 'scenario_id', '请选择要删除的已保存场景')
        removed = []
        kept = []
        for ref in workspace.scenario_refs:
            if not ref.artifact_id.startswith('ui-m2-'):
                kept.append(ref)
                continue
            try:
                item = self._read(ref)
            except (ValueError, TypeError, OSError) as exc:
                fail('history_unverifiable', 'scenario_refs', str(exc))
            if item.document.scenario.scenario_id == scenario_id:
                removed.append(ref)
            else:
                kept.append(ref)
        if not removed:
            fail('scenario_not_registered', 'scenario_id', '当前场景没有已登记的保存记录')
        previous = self.session.document
        try:
            self.session.revise(scenario_refs=tuple(kept))
            self.session.save()
        except (OSError, ValueError):
            self.session.document = previous
            self.session.state = 'save_failed'
            raise
        return tuple(removed)
