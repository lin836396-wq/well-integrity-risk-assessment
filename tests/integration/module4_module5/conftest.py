"""Existing M4 fixtures and M5 phase-1 population/frequency scaffolding.
Ground source Z=0 is an explicit D09 sampling restriction, not field data.
"""
import importlib.util
from pathlib import Path
import pytest
from contracts.m4_effect_field import PublicationContext
from modules.module4_fire_explosion.publication import publish_m4_effect_field
from modules.module5_risk.adapters import ingest_m4_publication
from modules.module5_risk.contracts import GridDefinition, RiskPoint, SourceRecord

TESTS=Path(__file__).resolve().parents[2]

def load(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

M4=load('d09_frozen_m4_fixtures',TESTS/'unit/module4/test_module4_router.py')
M5=load('d09_phase1_m5_fixtures',TESTS/'unit/module5/conftest.py')

def inputs(kind):
    s={"jet_fire":lambda:M4.jet_input("vertical"),"fireball":M4.fireball_input,"vce":M4.direct_vce_input}[kind]()
    s=type(s).model_validate({**s.model_dump(),"source_z_m":0.0})
    context=PublicationContext(publication_id=f'D09-{kind}-v1',calculation_batch_id='D09-development-20260926',
        scenario_id=s.scenario_id,physical_event_id=f'D09-event-{kind}',model_variant_id=s.model_version,
        source_record_id='SRC',input_data_origin='development_synthetic',
        input_source_description='Existing M4 router fixture; source Z explicitly set to ground for D09 development only; not field data',
        coordinate_origin_xyz_m=(0,0,0),x_axis_definition='local X east',y_axis_definition='local Y north',
        ground_reference='Explicit flat local z=0 plane; no terrain or absolute-elevation transform')
    radii={"jet_fire":(8.,16.),"fireball":(300.,600.),"vce":(25.,50.)}[kind]
    grid=GridDefinition(grid_id=f'D09-grid-{kind}',grid_version='development-v1',
        crs_definition='LOCAL: origin benchmark A; X east, Y north; z above flat ground',length_unit='m',
        support_type='point_set',points=tuple(RiskPoint(point_id=f'P{i}',global_x_m=s.source_x_m+r,
            global_y_m=s.source_y_m,evaluation_height_m=0) for i,r in enumerate(radii)))
    return s,context,grid

def risk_request(publication):
    d=ingest_m4_publication(publication)
    r=M5.make_request(d.consequence_type,tuple(v.value for v in d.values))
    trace=d.m4_publication_trace
    scenario=r.scenarios[0].model_copy(update=dict(scenario_id=trace.scenario_id,
        physical_event_id=trace.physical_event_id,model_variant_id=trace.model_variant_id,
        result_dataset_id=d.result_dataset_id))
    source=SourceRecord(record_id='SRC',version='D09-development-v1',
        locator='D09 explicit synthetic frequency/population; real-model effects, not engineering data',
        sha256_value=publication.dataset.artifact_sha256,approval_status='draft',approval_record_id=None)
    return r.model_copy(update=dict(risk_grid=d.grid,datasets=(d,),scenarios=(scenario,),sources=(source,)))

def make_development_bundle(kind):
    s,c,g=inputs(kind)
    p=publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json(indent=2).encode('utf-8'),context=c,target_grid=g)
    return s,p,risk_request(p)

@pytest.fixture
def bundle():
    return make_development_bundle

