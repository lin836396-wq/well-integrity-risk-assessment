import pytest
from test_ui_m2_scene_sources import app,no_solver,_build_project,_select_sources,_close
from modules.module1_basic_data.weather_data import RepresentativeWind


def test_new_input_refreshes_saved_weather_without_touching_old_scene(tmp_path,app):
    w,_,region,_,weather,_=_build_project(tmp_path,app)
    try:
        p=w.scenarios;_select_sources(p);p.collect()
        old=dict(p.doc.scenario.model_parameters.values)
        values={key:getattr(weather,key) for key in ('name','measurement_height_m','ambient_temperature_c',
            'ambient_absolute_pressure_kpa','mode','representative_wind','wind_rose_rows','station_name',
            'station_location','statistics_start_date','statistics_end_date','data_source','notes')}
        values.update(region_identities=((region.aggregate_id,region.version),),weather_id=weather.weather_id,
            version=weather.version,expected_etag=weather.etag,ambient_temperature_c=30.,
            representative_wind=RepresentativeWind(direction_code='N',direction_deg=0.,representative_speed_m_s=4.,stability_class='D'))
        updated=w.m1_data.weather_page.manager.save(**values)
        p.sync_current_base_inputs();p.collect();new=p.doc.scenario.model_parameters.values
        assert new['ambient_temperature_k']==pytest.approx(303.15)
        assert new['wind_y_m_s']==-4.
        assert p.weather_combo.currentData().content_sha256==updated.content_sha256
        assert old['ambient_temperature_k']==pytest.approx(288.15)
        assert old['wind_y_m_s']==-2.5
    finally:_close(w,app)
