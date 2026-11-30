"""Check current M1 dependencies without altering a frozen calculation."""
from .scenario_sources import ScenarioSourceCatalog, gas_components
from common.gas_identity import compare_components


def stale_base_reason(session, request):
    if session.document is None:return '当前项目未打开。'
    owner=request.get('workspace_id')
    if owner and owner!=session.document.workspace_id:return '结果不属于当前项目。'
    meta=request.get('metadata',{});inputs=request.get('inputs',{})
    refs={r.get('source_type'):r for r in meta.get('source_records',[])}
    trace=meta.get('well_adoption',{})
    ref=refs.get('m1_region_selection')
    if not ref and not trace:return ''  # Legacy contracts retain their own admission checks.
    rid=(ref or {}).get('record_id') or trace.get('region_id')
    version=(ref or {}).get('version') or trace.get('region_version')
    station_id=(ref or {}).get('station_id') or trace.get('station_id')
    catalog=ScenarioSourceCatalog(session)
    regions=[r for r in catalog.regions() if r.aggregate_id==rid]
    if not regions:return '基础区域已移除，旧结果仅供历史查看。'
    region=max(regions,key=lambda r:r.version)
    if str(region.version)!=str(version):return '基础区域版本已更新，请重新准备输入并计算。'
    station=next((s for s in region.stations if s.station_id==station_id),None)
    if station is None:return '基础井站已移除，旧结果不能用于新的下游计算。'
    if ref and ref.get('scene_local_leak_position') is False:
        if [inputs.get('source_x_m'),inputs.get('source_y_m')]!=[station.x_m,station.y_m]:
            return '基础井站位置已更新，请使用最新位置重新计算扩散。'
    elif trace and trace.get('original_xyz_m') and not trace.get('manual_adjusted'):
        if trace['original_xyz_m'][:2]!=[station.x_m,station.y_m]:
            return '基础井站位置已更新，请重新计算火灾爆炸后果。'
    if ref:
        if inputs.get('coordinate_system') and inputs['coordinate_system']!=region.coordinate_system:
            # Different schema optional fields are handled by existing frame checks.
            from .m6_spatial import require_same_local_frame
            try:require_same_local_frame(inputs['coordinate_system'],region.coordinate_system)
            except ValueError:return '基础坐标系已更新，请重新计算扩散。'
        weather_ref=refs.get('m1_weather_record')
        if weather_ref and weather_ref.get("condition_mode") != "wind_rose":
            weather=catalog.current_weather(region)
            if weather.record is None:return '当前基础气象无法核验：'+weather.message
            if (weather.record.weather_id,str(weather.record.version))!=(weather_ref.get('record_id'),str(weather_ref.get('version'))):
                return '基础气象资料已更新，请使用最新气象重新准备输入并计算扩散。'
            if weather_ref.get('source_sha256') and weather_ref['source_sha256']!=weather.record.content_sha256:
                return '基础气象资料内容已更新，请使用最新气象重新准备输入并计算扩散。'
    composition=meta.get('composition_source',{})
    if 'm1_gas_composition' in refs or composition.get('source_mode') in ('current_base_data','linked_dispersion'):
        gas=catalog.current_gas(region,station_id)
        if gas.record is None:return '当前基础气质无法核验：'+gas.message
        historical=inputs.get('components') if ref else composition.get('components')
        from .gas_compatibility import model_components
        historical=model_components(request.get('model'),historical)
        comparison=compare_components(gas_components(gas.record),historical)
        if comparison.status!='compatible':return '基础天然气组成已更新或历史来源无法核验，请重新计算对应后果。'+comparison.message
    monitored=[p for p in meta.get('evaluation_points',[]) if p.get('monitor_id')]
    if monitored:
        current={p.point_id:p for p in catalog.monitor_points(region)}
        for point in monitored:
            latest=current.get(point['monitor_id'])
            if latest is None or latest.version!=point.get('monitor_version') or point.get('original_xyz_m')!=[latest.x_m,latest.y_m,latest.height_m]:
                return '基础监测点已更新或移除，请重新采用当前监测点并计算后果。'
    return ''


def task_base_reason(runs, task):
    request=getattr(runs,'describe',runs.request)(task)
    if request.get('kind')=='link':
        upstream=request.get('metadata',{}).get('linked_task_id')
        if upstream:return stale_base_reason(runs.session(),runs.request(upstream))
    return stale_base_reason(runs.session(),request)
