"""Reviewed atomic region -> unchanged M1-M2 exact publication chain."""
from PIL import Image
from module1_support import publish, source_data
from data import standard_scenario
from modules.module1_basic_data.region_repository import RegionRepository
from modules.module1_basic_data.region_service import RegionAggregateService
from modules.module1_basic_data.region_contracts import Calibration
from modules.module1_basic_data import apply_published_context
from modules.module2_scenario import Module2ApplicationService, Module2Scenario

def test_reviewed_region_consumes_unchanged_861_contract(tmp_path):
    repo=RegionRepository(tmp_path/'data.sqlite')
    try:
        s=RegionAggregateService(repo,asset_root=tmp_path/'assets',owner_project_id='software-test')
        path=tmp_path/'map.png'; Image.new('RGB',(100,50)).save(path)
        cal=Calibration(region_name='测试区块非工程批准',east_west_m=1000.,north_south_m=500.,north_up=True,coordinate_type='WGS84',control_pixel_u=50.,control_pixel_v=25.,control_longitude_deg=105.,control_latitude_deg=30.,quality_origin='engineering_observed')
        a=s.create(cal,path,actor='author')
        data=source_data(); data.update(source_type='report',quality_origin='engineering_approved')
        evidence=publish(s.base,'source_record',data)
        a=s.validate(a.aggregate_id,1,actor='v',expected_etag=a.etag)
        a=s.approve(a.aggregate_id,1,reviewer='reviewer',evidence=evidence.ref,qualification_statement='软件测试显式模拟批准，不是工程资料',expected_etag=a.etag)
        a=s.publish(a.aggregate_id,1,publisher='publisher',expected_etag=a.etag)
        source,coordinate,project,well=a.members
        gas=publish(s.base,'gas_mixture',dict(mixture_name='90/10测试',composition_basis='mole_fraction',components=[
            dict(component_id='CH4',component_name='甲烷',mole_fraction=.9,molar_mass_kg_mol=.016043,property_source_id=source.ref.record_id),
            dict(component_id='H2S',component_name='硫化氢',mole_fraction=.1,molar_mass_kg_mol=.034081,property_source_id=source.ref.record_id)]),(source.ref,))
        bundle=s.base.build_publication_bundle(project=project.ref,well=well.ref,mixture=gas.ref,base_source=source.ref,publisher='publisher')
        scenario=apply_published_context(s.base,bundle,Module2Scenario(**standard_scenario(),scenario_name='软件接口测试'))
        snapshot,report=Module2ApplicationService().create_snapshot(scenario)
        assert report.can_snapshot and snapshot.grid_shape==(41,21)
        assert snapshot.source_x_m==500. and snapshot.source_y_m==250.
        assert snapshot.coordinate_system.coordinate_system_id==coordinate.ref.record_id
        assert snapshot.coordinate_system.length_unit=='m'
        assert s.base.verify_bundle(bundle)==bundle
    finally: repo.close()
