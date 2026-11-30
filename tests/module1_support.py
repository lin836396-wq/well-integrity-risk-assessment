"""Explicit synthetic source graph, no solver values or engineering defaults."""
from modules.module1_basic_data import Module1Service, SQLiteRepository

TIME='2026-09-27T08:00:00+08:00'

def source_data():
    return dict(source_type='synthetic',title='开发合成来源，不是工程气样',locator='fixture:module1',
                approval_status='approved',approved_by='evidence-reviewer',approved_at=TIME,
                quality_origin='development_synthetic')

def publish(service,kind,data,deps=()):
    r=service.create_draft(kind,data,actor='author',change_reason='synthetic test creation',dependencies=deps)
    report=service.validate_version(r.ref,actor='validator')
    assert not report.errors,report.errors
    service.approve_version(r.ref,reviewer='reviewer')
    return service.publish_version(r.ref,publisher='publisher')

def graph(path,engineering=False):
    service=Module1Service(SQLiteRepository(path))
    source=source_data()
    if engineering:source.update(source_type='report',quality_origin='engineering_approved',title='软件测试声明的已批准来源，不是实际工程认证')
    s=publish(service,'source_record',source)
    c=publish(service,'coordinate_system',dict(coordinate_system_name='测试局部XY',crs_type='local_cartesian',
        length_unit='m',origin_description='测试原点',x_axis_direction='正东方向',y_axis_direction='正北方向'),[s.ref])
    p=publish(service,'project_record',dict(project_name='测试井口项目',primary_coordinate_system_id=c.ref.record_id,
        source_record_ids=[s.ref.record_id]),[s.ref,c.ref])
    w=publish(service,'well_record',dict(project_id=p.ref.record_id,well_name='井-测试',coordinate_system_id=c.ref.record_id,
        coordinate_system_version='1',x_m=0.,y_m=0.,source_record_ids=[s.ref.record_id]),[s.ref,c.ref,p.ref])
    g=publish(service,'gas_mixture',dict(mixture_name='测试90/10',composition_basis='mole_fraction',components=[
        dict(component_id='CH4',component_name='甲烷',mole_fraction=.9,molar_mass_kg_mol=.016043,property_source_id=s.ref.record_id),
        dict(component_id='H2S',component_name='硫化氢',mole_fraction=.1,molar_mass_kg_mol=.034081,property_source_id=s.ref.record_id)]),[s.ref])
    records=dict(source=s,coordinate=c,project=p,well=w,mixture=g)
    bundle=service.build_publication_bundle(project=p.ref,well=w.ref,mixture=g.ref,base_source=s.ref,publisher='publisher')
    return service,records,bundle
