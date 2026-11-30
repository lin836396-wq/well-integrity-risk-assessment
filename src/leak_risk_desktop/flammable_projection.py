"""Read-only, cell-exact horizontal projection of saved VCE integration data."""
from __future__ import annotations
import math
import numpy as np
from .trial_service import loads


def load_projection(runs, task, request):
    # read() checks immutable input identity, owner and ALL saved artifact hashes.
    checked, state = runs.read(task)
    if state['status'] not in ('succeeded','partial') or checked != request:
        raise ValueError('可燃云投影所属结果不可用或与当前结果不一致。')
    if request['kind'] not in ('link','cloud'):
        return None, '独立VCE体积输入没有可追溯空间形状，不生成可燃云轮廓。'
    if 'flammable_projection.json' not in state.get('files',{}):
        return None, '该历史结果未保存可燃云投影资料；不会根据Vs虚构轮廓。'
    data=loads((runs.root/task/'flammable_projection.json').read_text(encoding='utf-8'))
    native=loads((runs.root/task/'result.json').read_text(encoding='utf-8'))
    summary=native['summary'];snapshot=request['inputs']['snapshot']
    from services.optimized_vce_link import OPTIMIZER_VERSION
    from common.grid import deterministic_grid_axis
    if data.get('version') != OPTIMIZER_VERSION:
        raise ValueError('可燃云投影版本不受支持。')
    for key in ('source_snapshot_id','source_scenario_id','source_run_id',
                'lfl_vol_percent','ufl_vol_percent','total_flammable_volume_m3','boundary_completeness_status'):
        if data.get(key) != summary.get(key):raise ValueError('可燃云投影与体积结果的来源或数值不一致。')
    for axis in ('x','y'):
        expected=deterministic_grid_axis(snapshot[f'domain_{axis}_min_m'],snapshot[f'domain_{axis}_max_m'],snapshot[f'grid_d{axis}_m']).to_float64()
        actual=np.asarray(data[f'{axis}_edges_m'],dtype=float)
        if not np.array_equal(expected,actual):raise ValueError('可燃云投影坐标与原扩散网格不一致。')
    xa,ya=data['x_edges_m'],data['y_edges_m'];seen=set();volumes=[]
    original={(c['cell_i'],c['cell_j']):c for c in native['cell_details'] if c['intervals']}
    for cell in data['positive_cells']:
        i,j=cell['cell_i'],cell['cell_j'];key=(i,j)
        if type(i) is not int or type(j) is not int or not (0<=i<len(ya)-1 and 0<=j<len(xa)-1) or key in seen:
            raise ValueError('可燃云投影包含无效或重复单元。')
        seen.add(key);source=original.get(key)
        thickness=cell['thickness_m']
        if (source is None or cell['intervals']!=source['intervals'] or
            thickness!=source['total_flammable_thickness_m'] or not math.isfinite(thickness) or thickness<=0):
            raise ValueError('可燃云投影区间与原积分不一致。')
        volumes.append((xa[j+1]-xa[j])*(ya[i+1]-ya[i])*thickness)
    if seen!=set(original) or not math.isclose(math.fsum(volumes),summary['total_flammable_volume_m3'],rel_tol=1e-12,abs_tol=1e-12):
        raise ValueError('可燃云投影单元缺失或体积核对不一致。')
    return data, data['semantics']


def cell_geometry(data):
    """Only unshared cell edges: disjoint islands and real holes remain open."""
    xa,ya=data['x_edges_m'],data['y_edges_m']
    occupied={(p['cell_i'],p['cell_j']) for p in data['positive_cells']}
    polygons=[];edges=[]
    for i,j in sorted(occupied):
        a,b,c,d=(xa[j],ya[i]),(xa[j+1],ya[i]),(xa[j+1],ya[i+1]),(xa[j],ya[i+1])
        polygons.append((a,b,c,d))
        for neighbor,edge in (((i-1,j),(a,b)),((i,j+1),(b,c)),((i+1,j),(c,d)),((i,j-1),(d,a))):
            if neighbor not in occupied:edges.append(edge)
    return polygons,edges
