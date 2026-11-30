"""Small checks that need no pytest installation or full project regression."""
from __future__ import annotations
import json, shutil, sys
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'02_软件源代码'/'src'))
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from modules.module3_dispersion.gaussian_transient_plume.dynamic_runner import iter_transient_plume_frames
from modules.module1_basic_data.monitor_points import MonitorPointRepository,MonitorPointService

PROJECT=ROOT/'04_计算与测试结果'/'89_整套内测联动_V0.1'/'手动内测项目_20261001_121704'/'内测项目.json'
OUTPUT=ROOT/'04_计算与测试结果'/'100_动态设置与监测点验收_V0.4.0'

def main():
    fixture=ROOT/'02_软件源代码'/'tests'/'unit'/'contracts'/'data'/'gaussian_transient_plume_doc_v03.json'
    snapshot=GaussianTransientPlumeInputSnapshot.model_validate_json(fixture.read_text(encoding='utf-8'))
    assert snapshot.release_start_time_s==5.0
    frames=list(iter_transient_plume_frames(snapshot))
    before=next(frame for frame in frames if frame.output_time_s==0.0)
    active=next(frame for frame in frames if frame.output_time_s==605.0)
    finite=before.field.mixture_kg_m3[np.isfinite(before.field.mixture_kg_m3)]
    assert finite.size and np.max(finite)==0.0
    active_values=active.field.mixture_kg_m3[np.isfinite(active.field.mixture_kg_m3)]
    assert active_values.size and np.max(active_values)>0.0

    document=json.loads(PROJECT.read_text(encoding='utf-8'))
    source=Path(document['m1_database']);copy=OUTPUT/'monitor_repository_delete_check.sqlite'
    shutil.copyfile(source,copy)
    repository=MonitorPointRepository(copy)
    try:
        service=MonitorPointService(repository,owner_workspace_id=document['workspace_id'])
        row=repository.db.execute('SELECT region_id,region_version FROM m1_monitor_points LIMIT 1').fetchone();assert row
        point=service.save(region_id=row[0],region_version=row[1],name='删除回读检查点',x_m=10,y_m=10,height_m=1.5)
        revised=service.save(region_id=row[0],region_version=row[1],name='删除回读检查点修改',x_m=11,y_m=12,height_m=2,point_id=point.point_id,version=point.version,expected_etag=point.etag)
        service.delete(revised.point_id,revised.version)
        assert all(item.point_id!=point.point_id for item in service.list(row[0],row[1]))
    finally:repository.close()
    report={'nonzero_release_start_s':5.0,'before_release_time_s':0.0,'before_release_finite_max':float(np.max(finite)),'plume_time_s':605.0,'plume_finite_max':float(np.max(active_values)),'monitor_delete_all_versions':'pass'}
    (OUTPUT/'非零泄漏开始与监测点删除检查.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))

if __name__=='__main__':main()
