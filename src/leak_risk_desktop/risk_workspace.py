"""Project-owned V1.4 editor and input adapter; no consequence solving."""
from __future__ import annotations
from common import feature_flags as features
import json,math,shutil
from pathlib import Path
from uuid import uuid4
from .trial_service import raw,sha,atomic
from .workspace import read_only
from modules.module5_risk.independent_grid import RiskGridConfig,PopulationAtom,RiskTarget,population_on_grid
from modules.module5_risk.v14 import RiskRequestV14,ThermalExposure,ToxicExposure
from modules.module5_risk.phase2_contracts import RiskRequestV13,CriteriaV13
from modules.module5_risk.scenario_frequency import evaluate,number,POLICY,TOXIC_POLICY,CONDITIONAL_DELAY,exposure_seconds,BRANCH_NOTE
from modules.module5_risk.object_population import PopulationPlan,evaluate_plan
from services.event_overlay import FrequencyBasis

SUFFIX='.risk-editor.json'

def validate_editor(data,owner):
    if not isinstance(data,dict) or data.get('version')!=1 or data.get('owner')!=owner:
        raise ValueError('风险评价资料的版本或项目归属不匹配。')
    if not isinstance(data.get('regions'),dict):raise ValueError('风险评价区域资料损坏。')
    for key,value in data['regions'].items():
        if value.get('grid'):
            grid=RiskGridConfig.model_validate(value['grid'])
            if grid.project_id!=owner or key!=f'{grid.region_id}:{grid.region_version}':raise ValueError('独立风险网格项目或区域绑定不匹配。')
        for atom in value.get('population',[]):PopulationAtom.model_validate(atom)
        for target in value.get('targets',[]):RiskTarget.model_validate(target)
        if value.get('population_plan') is not None:PopulationPlan.model_validate(value['population_plan'])
    return data

def save_editor(session,data):
    if not session.path or not session.document:raise ValueError('请先保存项目。')
    if session.readonly:raise ValueError('当前项目只读，风险设置未保存。')
    validate_editor(data,session.document.workspace_id)
    for region in data['regions'].values():
        for row in region.get('rows', []):
            if row.get('selected') and row.get('kind')=='toxic_dispersion':
                evaluate(row)
                exposure_seconds(row.get('exposure_s'))
    path=Path(session.path).with_suffix(SUFFIX)
    if path.exists() and read_only(path):raise ValueError('风险设置文件只读，原设置未改动。')
    if path.exists():
        prior=json.loads(path.read_text(encoding='utf-8'))
        legacy=any(row.get('frequency_policy') not in (POLICY,TOXIC_POLICY)
                   for region in prior.get('regions',{}).values() for row in region.get('rows',[]))
        legacy_population=any(r.get('population') and not r.get('population_plan') for r in prior.get('regions',{}).values())
        legacy_object_population=any(r.get('population_plan',{}).get('policy')=='object_cells_v1' for r in prior.get('regions',{}).values() if r.get('population_plan'))
        if legacy or legacy_population or legacy_object_population:
            backup=path.with_name(path.name+'.before-branches-'+sha(path.read_bytes())[:12]+'.bak')
            if not backup.exists():shutil.copy2(path,backup)
    atomic(path,data)

def load_editor(session):
    owner=session.document.workspace_id if session.document else None
    path=Path(session.path).with_suffix(SUFFIX) if session.path else None
    if path and path.exists():return validate_editor(json.loads(path.read_text(encoding='utf-8')),owner)
    return dict(version=1,owner=owner,regions={})

def binding(request):
    meta=request.get('metadata',{});rid,version=meta.get('region_id'),meta.get('region_version')
    for r in meta.get('source_records',[]):
        if r.get('source_type')=='m1_region_selection':rid,version=r['record_id'],r['version']
    return rid,int(version) if version is not None else None

def source_record(key,data,basis,approved=False):
    return dict(record_id=key,version='risk_v1.4',locator=basis,sha256_value=sha(raw(data)),
                approval_status='approved' if approved else 'draft',
                approval_record_id='user_phase2_instructions_20260926_section_D07' if approved else None)

def build_request(runs,config,rows,atoms=(),targets=(),toxic_profile=None,population_plan=None,*,progress=None,cancel=None):
    height_explicit=('height_m' in config if isinstance(config,dict) else 'height_m' in config.model_fields_set)
    config=RiskGridConfig.model_validate(config);targets=tuple(RiskTarget.model_validate(t) for t in targets)
    atoms=tuple(PopulationAtom.model_validate(a) for a in atoms)
    if config.project_id!=runs.owner:raise ValueError('风险网格与当前项目不匹配。')
    # Always refresh saved base population fields for a NEW request. Historical
    # requests/results never pass through this adapter and remain immutable.
    from .m6_gis_data import M1SpatialReader
    from .risk_target_population import sync_targets
    reader=M1SpatialReader(runs.session())
    context=next((c for ref,_,_ in reader.list_regions() for c in [reader.load(ref)]
                  if (c.region_id,c.version)==(config.region_id,config.region_version)),None)
    if context is None:raise ValueError('风险人口：当前项目的区域版本不存在。')
    targets=tuple(sync_targets(context,targets))
    if population_plan is not None:
        from modules.module5_risk.object_population import snapshot_objects
        population_plan=PopulationPlan.model_validate(population_plan).model_copy(update={'objects':snapshot_objects(context)})
    if not rows:raise ValueError('风险评价 → 事故场景：请至少选择一个事故场景')
    if len({r['task'] for r in rows})!=len(rows):raise ValueError('同一后果结果被重复选择。')
    from .risk_sources import source_notice
    changed=source_notice(runs,[r['task'] for r in rows])
    if changed:raise ValueError(changed)
    height_basis='既有地面评价约定' if config.height_m==0 else '已保存的明确评价高度'
    if (not height_explicit and len(rows)==1 and rows[0].get('kind')=='toxic_dispersion'
            and not targets and not atoms and population_plan is None and not context.populations and not context.targets):
        original=runs.request(rows[0]['task'])
        from contracts.m3_input import M3InputSnapshot
        from .scenario_workspace import DEGADIS
        plane=original['inputs']['evaluation_height_m'] if original.get('model')==DEGADIS else M3InputSnapshot.model_validate(original['inputs']).eval_height_m
        config=config.model_copy(update={'height_m':plane})
        height_basis='无地面人口或目标高度约束，继承自所选扩散结果'
    from modules.module5_risk.independent_grid import MAX_RISK_WORK
    # Reject certain over-budget requests before allocating up to a million
    # point contracts. Exact target de-duplication is checked after definition.
    if len(rows)*config.count>MAX_RISK_WORK:
        raise ValueError(f'风险网格{config.count:,}格 × 已选{len(rows)}个场景 = {len(rows)*config.count:,}个组合，超过上限{MAX_RISK_WORK:,}；请调整范围、尺寸或所选场景。')
    grid,target_ids=config.definition(targets)
    if len(rows)*len(grid.points)>MAX_RISK_WORK:raise ValueError(f'含防护目标共{len(grid.points):,}个评价点 × {len(rows)}个场景，超过上限{MAX_RISK_WORK:,}；请调整范围、尺寸或场景。')
    steady_factors={};selection_basis={}
    sources={};scenarios=[];datasets=[];publications=[];thermal=[];toxic=[];effects=[];exposures=[];trees={};height_audits=[]
    for row in rows:
        task=row['task'];request,state=runs.read(task);name=request.get('metadata',{}).get('name',task)
        from .vce_center_state import stale_reason
        changed=stale_reason(runs,task)
        if changed:raise ValueError(f'场景“{name}”：'+changed)
        if state.get('status')!='succeeded':raise ValueError(f'场景“{name}”：后果结果未完整完成或已失效，请到上游检查。')
        if binding(request)!=(config.region_id,config.region_version):raise ValueError(f'场景“{name}”：区域或版本不匹配，请选择同区域后果。')
        from .scenario_workspace import DEGADIS
        heavy=request.get('model')==DEGADIS
        if heavy:
            from services.degadis_risk_sampling import prepare_degadis_h2s
            d,audit=prepare_degadis_h2s(runs,task,grid,progress=lambda done,total:
                progress(f'正在读取“{name}”重气H₂S浓度',int(done*100/max(1,total))) if progress else None,cancel=cancel)
            audit.update(scenario_name=name,height_basis=height_basis)
            height_audits.append(audit)
        else:d=runs.dataset(task)
        from modules.module5_risk.local_frame import same_frame
        if not same_frame(d.grid.crs_definition,config.crs_definition):raise ValueError(f'场景“{name}”：后果坐标定义与独立风险网格不一致。')
        if row.get('kind')!=d.consequence_type:raise ValueError(f'场景“{name}”：事故类型与后果来源不一致。')
        publication_text=None
        if d.consequence_type=='toxic_dispersion' and d.model_version=='gaussian_briggs_v1.1' and not d.synthetic:
            from services.steady_risk_sampling import prepare_steady_h2s
            if progress:progress(f'正在对齐“{name}”评价高度并读取H₂S浓度',0)
            d,audit=prepare_steady_h2s(d,raw(request['inputs']),grid,
                progress=lambda done,total:progress(f'正在获取“{name}”对应高度的H₂S浓度',int(done*100/max(1,total))) if progress else None,
                cancel=cancel)
            audit.update(source_task=task,scenario_name=name,height_basis=height_basis)
            height_audits.append(audit)
        # Only a verified D09 publication carries the historical model inputs
        # needed for new positions. Legacy point-only datasets keep their
        # existing exact-support semantics; never manufacture a publication.
        if d.consequence_type in ('vce','jet_fire','fireball') and d.producer_module=='module4' and d.m4_publication_trace is not None:
            from contracts.m4_effect_field import M4EffectPublication
            if d.consequence_type=='vce':
                from services.vce_risk_publication import prepare_vce_publication as prepare_publication
            else:
                from services.thermal_risk_publication import prepare_thermal_publication as prepare_publication
            label={'vce':'VCE超压','jet_fire':'喷射火热辐射','fireball':'火球热辐射'}[d.consequence_type]
            published=M4EffectPublication.model_validate_json((runs.root/task/'publication.json').read_text(encoding='utf-8'))
            if published.dataset!=d:raise ValueError(f'场景“{name}”：{label}发布与已选后果结果不一致。')
            if progress:progress(f'正在准备“{name}”独立风险位置的{label}（采用原计算输入）',0)
            prepared=prepare_publication(published,grid,
                progress=lambda done,total:progress(f'正在发布“{name}”风险位置{label}（本阶段）',int(done*100/total)) if progress else None,
                cancel=cancel)
            d=prepared.dataset;publication_text=prepared.model_dump_json()
        try:values,probability,annual=evaluate(row,d.consequence_type)
        except ValueError as exc:raise ValueError(f'事故场景“{name}” → {exc}') from None
        if row.get('frequency_basis') is not None:
            declared=FrequencyBasis.model_validate(row['frequency_basis'])
            if declared.included or declared.frequency_a_inv!=values['frequency']:
                raise ValueError(f'场景“{name}”：输入须为初始事故频率，已有概率权重不能重复计入。')
            for factor in declared.remaining:
                if factor.kind in ('weather','wind_direction'):
                    key='weather_probability' if factor.kind=='weather' else 'wind_probability'
                    if values[key]!=factor.value:raise ValueError(f'场景“{name}”：气象因子与频率来源不一致。')
        row=dict(row,frequency=values['frequency'],probability=probability)
        policy=TOXIC_POLICY if d.consequence_type=='toxic_dispersion' else POLICY
        basis='用户逐项确认的事故分支参数；'+policy
        event=d.m4_publication_trace.physical_event_id if d.m4_publication_trace else d.source_scenario_id
        variant=d.m4_publication_trace.model_variant_id if d.m4_publication_trace else d.model_version
        meta=request.get('metadata',{})
        met='source_conditions'
        linked=meta.get('linked_task_id')
        met_meta=runs.request(linked).get('metadata',{}) if linked else meta
        if 'weather_case_id' in met_meta or 'weather_case' in met_meta:
            from .weather_batch import WeatherCombination
            case=WeatherCombination.model_validate(met_meta.get('weather_case'))
            met=case.case_id
            if met_meta.get('weather_case_id')!=met or not met_meta.get('source_task_id'):
                raise ValueError(f'场景“{name}”：气象工况身份或原始泄漏事件缺失。')
            if values['weather_probability']!=case.joint_probability or values['wind_probability']!=1:
                raise ValueError(f'场景“{name}”：已保存风向、风速及稳定度联合概率为{case.joint_probability:g}，请使用该天气概率并将独立风向因子设为1，避免重复计入。')
            parent=runs.request(met_meta['source_task_id'])
            event=parent.get('inputs',{}).get('scenario_id') or parent.get('inputs',{}).get('source_scenario_id')
            if not event:raise ValueError(f'场景“{name}”：无法确定气象工况的原始泄漏事件。')
        frequency_id='frequency:'+event
        shared=(row['frequency'],values['weather_probability'],values['wind_probability'],values['immediate_probability'])
        tree=trees.setdefault(event,dict(frequency=shared[0],probability=0.,conditions={}))
        if tree['frequency']!=shared[0]:raise ValueError(f'场景“{name}”：同一物理事故的初始频率因子不一致。')
        batch=met_meta.get('weather_batch_id')
        if tree.setdefault('weather_batch',batch)!=batch:
            raise ValueError(f'场景“{name}”：同一事故的气象分布来自不同批次，不能确认工况互斥。')
        conditions=tree['conditions']
        if met not in conditions and conditions and ('source_conditions' in conditions or met=='source_conditions'):
            raise ValueError(f'场景“{name}”：缺少可区分的气象分支，不能重复采用同一事件。')
        leaf=conditions.setdefault(met,dict(shared=shared,kinds=set(),delayed=None,origin=None))
        if leaf['shared']!=shared:
            previous=leaf['shared']
            raise ValueError(f'场景“{name}”：与已选场景属于同一物理事故 {event}，频率因子不一致。'
                f'本场景初始事故频率={shared[0]:g}次/年，已选场景={previous[0]:g}次/年；'
                f'本场景天气/风向/立即点火概率={shared[1:]}，已选场景={previous[1:]}。'
                '请在事故场景与频率核对，或分别进行单场景评价；不自动修改参数。')
        origin=task if d.consequence_type=='toxic_dispersion' else linked
        if origin and leaf['origin'] and origin!=leaf['origin']:
            raise ValueError(f'场景“{name}”：同一事件关联了不同的扩散结果版本，不能确认是同一气象和释放条件。')
        if origin:leaf['origin']=origin
        if d.consequence_type in leaf['kinds']:
            raise ValueError(f'场景“{name}”：同一事故及气象条件的点火分支重复，不得重复选入历史任务或模型变体。')
        if d.consequence_type in ('jet_fire','fireball') and leaf['kinds'] & {'jet_fire','fireball'}:
            raise ValueError(f'场景“{name}”：同一初始事故的喷射火和火球重复占用立即点火分支；请只选择一个有依据的模型。')
        delay=values.get(CONDITIONAL_DELAY,values.get('delayed_probability'))
        if delay is not None:
            if leaf['delayed'] is not None and leaf['delayed']!=delay:raise ValueError('同一初始事故的延迟点火条件概率必须一致。')
            leaf['delayed']=delay
        leaf['kinds'].add(d.consequence_type);tree['probability']+=probability
        sources[frequency_id]=source_record(frequency_id,dict(frequency=row['frequency']),basis)
        probability_id='joint:'+task
        ledger=FrequencyBasis(frequency_a_inv=annual,source_id=probability_id,initial_frequency_included=True,
                              included=('weather','wind_direction','ignition_branch'))
        sources[probability_id]=source_record(probability_id,dict(policy=policy,kind=d.consequence_type,frequency_ledger=ledger.model_dump(),**values),basis)
        sources[d.source_record_id]=source_record(d.source_record_id,d.model_dump(mode='json'),f'场景“{name}”；项目内后果结果 '+task)
        sid=('toxic_dispersion:'+d.source_scenario_id) if d.consequence_type=='toxic_dispersion' else d.source_scenario_id
        selection_basis[sid]=dict(name=name,task=task,result_id=d.result_dataset_id,
            source_scenario_id=d.source_scenario_id,kind=d.consequence_type,model_version=d.model_version,
            weather_source=linked or task,weather_case_id=met,selection_rule='selected_absolute_frequency_v1')
        if d.consequence_type!='toxic_dispersion':selection_basis[sid]['factors']=values
        if sid in {s['scenario_id'] for s in scenarios}:raise ValueError(f'场景“{name}”：同一场景存在重复结果或模型变体，请只选一个。')
        effect_id=exposure_id=None
        if d.consequence_type in ('jet_fire','fireball'):
            thermal.append(ThermalExposure(scenario_id=sid,input_time_s=number(row.get('exposure_s'),'exposure_s'),basis='风险评价中明确设置的暴露时间；非泄漏持续时间'))
        elif d.consequence_type=='toxic_dispersion':
            if not toxic_profile:
                from modules.module5_risk.builtin_h2s import profile
                toxic_profile=profile()
            # Preserve the approved profile verbatim. Explicit user duration
            # is versioned separately; no approval is fabricated for that input.
            effect=dict(toxic_profile['effect']);exposure=dict(toxic_profile['exposure'])
            seconds=exposure_seconds(row.get('exposure_s'))
            if heavy:
                release=float(request['inputs']['release_duration_s'])
                if not math.isfinite(release) or release<=0:raise ValueError('重气释放持续时间必须为有限正数。')
                audit.update(requested_exposure_s=seconds,effective_exposure_s=min(seconds,release,1800.))
                seconds=audit['effective_exposure_s']
                selection_basis[sid]['exposure_basis']=dict(requested_s=audit['requested_exposure_s'],
                    release_duration_s=release,effective_s=seconds,policy=audit['exposure_basis'])
            steady_factors[sid]=values
            toxic.append(ToxicExposure(scenario_id=sid,input_time_s=seconds))
            effect_id=effect['effect_config_id'];exposure_id=exposure['exposure_config_id']
            if effect not in effects:effects.append(effect)
            if exposure not in exposures:exposures.append(exposure)
            for item in toxic_profile['sources']:sources[item['record_id']]=item
        scenarios.append(dict(physical_event_id=event,scenario_id=sid,model_variant_id=variant,consequence_type=d.consequence_type,
            frequency_source_id=frequency_id,frequency_allocation_group=event,mutual_exclusion_group=event+':'+met+':'+d.consequence_type,
            conditional_probability=probability,annual_frequency=annual,release_frequency_a_inv=row['frequency'],
            probability_source_id=probability_id,probability_definition=policy+'；'+(BRANCH_NOTE if policy==TOXIC_POLICY else '气象和点火分支各计一次'),factor_ids=('joint_leaf',),
            selected_for_risk=True,result_dataset_id=d.result_dataset_id,effect_config_id=effect_id,exposure_config_id=exposure_id,
            population_state_id='risk_population' if atoms or population_plan is not None else None,release_scenario_id=event,event_branch_id=d.consequence_type,
            met_bin_id=met))
        datasets.append(d)
        if d.m4_publication_trace:publications.append(publication_text or (runs.root/task/'publication.json').read_text(encoding='utf-8'))
    frequency_trees=[]
    for event,data in trees.items():
        if data['probability']>1+1e-10:raise ValueError('同一物理事故已选联合分支概率之和大于1；请检查重复计频。')
        # No inferred completeness claim: residual preserves all unselected mass.
        frequency_trees.append(dict(frequency_allocation_group=event,release_scenario_id=event,exhaustive=False,
            residual_probability=max(0.,1-data['probability']),source_record_id='frequency:'+event))
    population=[]
    if population_plan is not None:
        population_plan=PopulationPlan.model_validate(population_plan)
        if atoms:raise ValueError('对象分配不能与旧人口范围重复计入。')
    if atoms or population_plan is not None:
        people,audit=evaluate_plan(config,population_plan) if population_plan is not None else population_on_grid(config,atoms)
        popid='population:'+config.grid_id
        sources[popid]=source_record(popid,population_plan.model_dump(mode='json') if population_plan is not None else [a.model_dump(mode='json') for a in atoms],
            '用户确认人口对象到网格的分配；未完成保持未知' if population_plan is not None else '原始空间范围均匀密度面积映射；未知未补零')
        for pid,n in people.items():population.append(dict(population_cell_id=pid,population_membership_id=pid,population_version=str(config.revision),
            population_state_id='risk_population',population_count=n,source_record_id=popid,spatial_mapping_record_id=('object_cells:' if population_plan is not None else 'area_overlap:')+config.sha256(),
            allocations=[dict(risk_point_id=pid,weight=1.)],exposure_group='unprotected',occupancy_basis='all_present'))
    from modules.module5_risk.social_population import population_account,POLICY as POPULATION_POLICY
    _,extra,population_audit=population_account(config,population_plan,atoms,targets)
    for pid,(n,point_id,target) in extra.items():
        source='point-population:'+target.target_id
        sources[source]=source_record(source,target.model_dump(mode='json'),'基础数据独立点人口；在原坐标及原高度取后果，不摊入任意网格')
        population.append(dict(population_cell_id=pid,population_membership_id=target.target_id,
            population_version=target.population_source_version,population_state_id='risk_population',population_count=n,
            source_record_id=source,spatial_mapping_record_id='exact_target:'+config.sha256(),
            allocations=[dict(risk_point_id=point_id,weight=1.)],exposure_group='unprotected',occupancy_basis='all_present'))
    if population:
        for scenario in scenarios:scenario['population_state_id']='risk_population'
    classifications=[]
    for t in targets:
        source='target:'+t.target_id;sources[source]=source_record(source,t.model_dump(mode='json'),t.basis or '目标类别/设施状态尚待核对')
        classifications.append(dict(risk_point_id=target_ids[t.target_id],target_category=t.category,facility_status=t.facility_status,source_record_id=source))
    # Two targets can occupy one position. Classifications stay in the extension;
    # do not overwrite one another in the legacy one-classification-per-point map.
    classifications=[]
    criteria=CriteriaV13.model_validate_json((Path(__file__).parents[1]/'modules/module5_risk/data/criteria_owner_20260926_v1.3.json').read_text(encoding='utf-8'))
    sources[criteria.source_record_id]=source_record(criteria.source_record_id,criteria.model_dump(mode='json'),criteria.approval_record_id,True)
    base=RiskRequestV13(schema_version='m5_risk_exchange_v1.3',project_id=runs.owner,calculation_run_id=uuid4().hex,
        scenario_set_version='selected-'+sha(raw(sorted(r['task'] for r in rows))),operator_id='interactive-user',risk_grid=grid,
        scenarios=tuple(scenarios),datasets=tuple(datasets),sources=tuple(sources.values()),effects=tuple(effects),exposures=tuple(exposures),
        population=tuple(population) if population else None,criteria=criteria,mapping_method='bilinear_valid',mapping_config_version='approved_same_state_bilinear_v1',
        requested_scope=('ir','societal','judgement') if population else ('ir','judgement'),selected_scenario_ids=tuple(s['scenario_id'] for s in scenarios),
        frequency_trees=tuple(frequency_trees),target_classifications=tuple(classifications),ir_qualification=None,m4_publications_json=tuple(publications))
    return RiskRequestV14(base=base,selection_basis=selection_basis,steady_factors=steady_factors,independent_grid=config,thermal_exposures=tuple(thermal),toxic_exposures=tuple(toxic),population_atoms=atoms,population_plan=population_plan,targets=targets,source_tasks=tuple(r['task'] for r in rows),population_policy=POPULATION_POLICY,height_alignment=tuple(height_audits))
