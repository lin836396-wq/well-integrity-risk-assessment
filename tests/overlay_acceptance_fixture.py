"""Persist existing two-branch algebra fixtures for source/frozen UI acceptance.

No solver, production bypass or original case edits. Destination must be new.
Run with the source and tests directories on PYTHONPATH.
"""
from pathlib import Path
from copy import deepcopy
from uuid import uuid4

from module5_phase2_support import make_v13
from unit.ui_workbench.test_saved_risk_overlay import saved
from leak_risk_desktop.workspace import Workspace
from leak_risk_desktop.trial_service import TrialRuns, LANE, put, raw, sha
from modules.module5_risk.v14 import RiskRequestV14, RiskResultV14
from modules.module5_risk.independent_grid import PopulationAtom
from modules.module5_risk.phase2_contracts import RiskResultV13
from modules.module5_risk.phase2_policy import build_fn_v13
from modules.module5_risk.scenario_frequency import POLICY


def create(destination):
    destination = Path(destination).resolve()
    destination.mkdir(exist_ok=False)
    template = make_v13('vce').model_dump(mode='json')
    project = destination / '风险叠加双图可控验收.json'
    put(project, Workspace(workspace_id=template['project_id'],
        name='可控验收：两个独立事故（非真实工程案例）').model_dump(mode='json'))
    runs = TrialRuns(project)
    runs.root.mkdir()

    def persist(task, kind, model, inputs, metadata, output=None):
        folder = runs.root / task
        folder.mkdir()
        body = dict(kind=kind, model=model, inputs=inputs, options={}, metadata=metadata)
        request = dict(version=LANE, workspace_id=runs.owner, task_id=task,
            created_at='2026-11-23T00:00:00+00:00', content_sha256=sha(raw(body)), **body)
        put(folder / 'request.json', request)
        put(folder / 'binding.json', dict(request_sha256=sha((folder/'request.json').read_bytes())))
        name = 'result.json' if output is not None else 'dataset.json'
        put(folder/name, output if output is not None else {'acceptance_fixture': True})
        put(folder/'state.json', dict(status='succeeded', message='已保存的可控代数验收结果；未运行求解器',
            files={name:sha((folder/name).read_bytes())}))

    for index, rate, deaths in ((1, .001, 2), (2, .002, 5)):
        task, source, parent = (uuid4().hex for _ in range(3))
        sid = f'INDEPENDENT-{index}'
        original = saved(sid, rate, deaths)
        base = deepcopy(template)
        grid = original.grid.model_copy(update={'project_id':runs.owner})
        base['risk_grid'] = grid.definition()[0].model_dump(mode='json')
        base['calculation_run_id'] = task
        base['selected_scenario_ids'] = [sid]
        scene = base['scenarios'][0]
        scene.update(scenario_id=sid, physical_event_id=sid, release_scenario_id=sid,
            event_branch_id=sid, release_frequency_a_inv=rate*4,
            conditional_probability=.25, annual_frequency=rate, probability_definition=POLICY)
        base['datasets'][0]['source_scenario_id'] = sid
        base['frequency_trees'][0]['release_scenario_id'] = sid
        for i, population in enumerate(base['population']):
            population['population_cell_id'] = f'cell:0:{i}'
            population['allocations'] = [dict(risk_point_id=f'cell:0:{i}', weight=1.)]
        factors = dict(frequency=rate*4,weather_probability=1.,wind_probability=1.,
            immediate_probability=.5,delayed_probability=.5)
        atom = PopulationAtom(atom_id='p',region_id='r',region_version=1,xmin=0,xmax=20,
            ymin=0,ymax=10,people=66,basis='可控验收固定人口，非工程人口',source_id='SRC')
        request = RiskRequestV14(base=base,independent_grid=grid,population_atoms=(atom,),
            source_tasks=(source,),selection_basis={sid:dict(task=source,result_id='D',factors=factors)})
        ledger = original.fatalities[0].population_contributions[0].model_copy(update={
            'population_count':66.,'mean_death_probability':deaths/66.})
        fatalities = (original.fatalities[0].model_copy(update={
            'population_in_scope':66.,'population_contributions':(ledger,)}),)
        digest = request.sha256()
        result = RiskResultV13(project_id=runs.owner,calculation_run_id=task,
            execution_status='succeeded',quality_status='SCREENING_ONLY',societal_quality_status='SCREENING_ONLY',
            judgement_status='NOT_JUDGED',started_at='acceptance',finished_at='acceptance',input_sha256=digest,
            individual_risk=[dict(point=p,risk_a_inv=original.values[p.point_id],coverage_ratio=1.,
                quality_status='SCREENING_ONLY',judgement_status='NOT_JUDGED') for p in request.base.risk_grid.points],
            grouped_risk=(),contributions=(),scenario_fatalities=fatalities,fn_curve=build_fn_v13(fatalities),
            issues=(),traceability=(),selection=None,screening_comparison=None,exposure_audit=(),
            ir_quality_status='SCREENING_ONLY',physical_result_sha256=None)
        out = RiskResultV14(input_sha256=digest,grid=grid,targets=(),result=result,status='succeeded')
        persist(parent,'m3','gaussian_briggs_v1.1',dict(scenario_id=sid,wind_x_m_s=1.,wind_y_m_s=0.,stability_class='D'),
            dict(name=f'可控独立事故 {index}',region_id='r',region_version=1))
        persist(source,'m4','vce',dict(scenario_id=sid,source_x_m=0,source_y_m=0,source_z_m=0),
            dict(region_id='r',region_version=1,linked_task_id=parent))
        persist(task,'m5','risk_v14',request.model_dump(mode='json'),
            dict(name=f'可控风险 {index}',region_id='r',region_version=1),out.model_dump(mode='json'))
    return project


if __name__ == '__main__':
    import sys
    print(create(sys.argv[1]))
