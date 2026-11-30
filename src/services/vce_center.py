"""Equivalent ground centre metadata; no ignition or new consequence physics."""
import math

METHOD = 'vertical-interval-volume-weighted-xy-v1'


def volume_center(projection):
    """Use the actual column integral, including unequal boundary cell areas."""
    xa, ya = projection['x_edges_m'], projection['y_edges_m']
    cells = projection['positive_cells']; rows = []; seen = set()
    if not cells:raise ValueError('未检出可燃体积，不能生成等效爆炸中心候选。')
    for cell in cells:
        i,j = cell['cell_i'],cell['cell_j']
        if (i,j) in seen or not (0<=i<len(ya)-1 and 0<=j<len(xa)-1):
            raise ValueError('积分单元重复或坐标不完整，不能生成候选。')
        seen.add((i,j))
        a,b,c,d=xa[j],xa[j+1],ya[i],ya[i+1]
        h=cell['thickness_m'];v=(b-a)*(d-c)*h
        if not all(math.isfinite(t) for t in (a,b,c,d,h,v)) or b<=a or d<=c or h<=0:
            raise ValueError('可燃柱体积或坐标无效，不能生成候选。')
        rows.append(((a+b)/2,(c+d)/2,v,a,b,c,d))
    total=math.fsum(r[2] for r in rows)
    if not math.isclose(total,projection['total_flammable_volume_m3'],rel_tol=1e-12,abs_tol=1e-12):
        raise ValueError('单元体积与Vs不一致，不能生成候选。')
    x=math.fsum(r[0]*r[2] for r in rows)/total;y=math.fsum(r[1]*r[2] for r in rows)/total
    inside=any(a<=x<=b and c<=y<=d for _,_,_,a,b,c,d in rows)
    warnings=[]
    if not inside:warnings.append('加权中心落在可燃云投影之外或区域间隙，请人工核查；未吸附或改回泄漏点。')
    if projection.get('boundary_completeness_status')=='possibly_truncated':
        warnings.append('原计算域可能截断云团；候选仅基于当前采样域。')
    return dict(method=METHOD,x_m=x,y_m=y,z_m=0.,volume_m3=total,
                inside_projection=inside,warnings=warnings,
                source_snapshot_id=projection.get('source_snapshot_id'),source_run_id=projection.get('source_run_id'))


def validate_center(meta, x, y, z):
    if not all(type(v) in (float,int) and math.isfinite(v) for v in (x,y,z)) or z!=0:
        raise ValueError('等效爆炸中心 → 坐标：X/Y必须为有限数值；当前地面模型高度仅支持0 m。')
    if meta is None:return  # old immutable inputs keep their original centre
    if meta.get('version')!=1 or meta.get('mode') not in ('manual','volume_weighted'):
        raise ValueError('等效爆炸中心选择方式或资料版本不受支持。')
    if meta.get('xyz_m')!=[x,y,z]:raise ValueError('等效爆炸中心坐标与采用快照不一致。')
    if meta['mode']=='volume_weighted' and (not meta.get('integral_task') or meta.get('method')!=METHOD):
        raise ValueError('等效爆炸中心 → 可燃云候选：缺少可核验的积分来源，请先生成候选。')
