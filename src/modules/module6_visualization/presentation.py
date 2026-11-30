"""Display geometry, sampled diagnostics and trace-preserving static export."""
from __future__ import annotations
from pathlib import Path
import csv
import hashlib
import html
import json
import math
from typing import Sequence
import numpy as np
from .contracts import DisplayView, DisplayError
from leak_risk_desktop import SYSTEM_NAME

def checked(view: DisplayView) -> DisplayView:
    if type(view) is not DisplayView:raise DisplayError('contract_mismatch','view','DisplayView required')
    return DisplayView.model_validate(view.model_dump())

def plane_grid(view: DisplayView):
    """Return exact Cartesian samples, or None. No interpolation or infill."""
    v=checked(view)
    if not v.samples:return None
    xs=sorted({p.x_m for p in v.samples});ys=sorted({p.y_m for p in v.samples})
    if len(xs)*len(ys)!=len(v.samples):return None
    records={(p.x_m,p.y_m):p for p in v.samples}
    if len(records)!=len(v.samples):return None
    a=np.array([[np.nan if records[x,y].value is None else records[x,y].value for x in xs] for y in ys],dtype=float)
    return np.array(xs),np.array(ys),a

def sampled_threshold_extent(view: DisplayView, *, origin_xy_m: tuple[float,float]) -> tuple[dict,...]:
    """Lower-bound sampled radius only; not a continuous/infinite-domain maximum."""
    v=checked(view)
    if len(origin_xy_m)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) for x in origin_xy_m):
        raise DisplayError('input_error','origin_xy_m','Explicit finite coordinate origin required')
    x0,y0=origin_xy_m;rows=[]
    for t in v.thresholds:
        hits=[p for p in v.samples if p.value is not None and p.value>=t.value]
        far=max((math.hypot(p.x_m-x0,p.y_m-y0) for p in hits),default=None)
        if far is not None and not math.isfinite(far):raise DisplayError('numerical_error','distance','Derived distance is not finite')
        rows.append(dict(threshold_id=t.threshold_id,threshold=t.value,unit=t.unit,hit_count=len(hits),
            maximum_sampled_distance_m=far,unknown_count=sum(p.value is None for p in v.samples),
            scope='finite_sampled_nodes_not_continuous_maximum',basis=t.basis))
    return tuple(rows)

def sampled_arrivals(view: DisplayView) -> tuple[dict,...]:
    """Never infer zero between records, never infer exact physical first arrival."""
    v=checked(view);rows=[]
    for t in v.thresholds:
        index=next((i for i,p in enumerate(v.series) if p.value is not None and p.value>=t.value),None)
        rows.append(dict(threshold_id=t.threshold_id,first_sampled_hit_s=None if index is None else v.series[index].time_s,
            previous_sample_s=None if index is None or index==0 else v.series[index-1].time_s,
            status='no_sampled_hit_not_proof_of_no_arrival' if index is None else 'first_sampled_hit_not_exact_arrival',
            unknown_before_hit=any(p.value is None for p in (v.series if index is None else v.series[:index])),
            method='no_temporal_interpolation',basis=t.basis))
    return tuple(rows)

def contour_segments(view: DisplayView, level: float):
    """Display-only piecewise-linear triangles (SW-NE diagonal).

    No segment through any quadrilateral containing an unknown corner. Segment
    endpoints are not new physical samples and never enter a solver or risk sum.
    """
    if type(level) not in (int,float) or not math.isfinite(level) or level<=0:
        raise DisplayError('input_error','level','Positive finite display contour level required')
    grid=plane_grid(view)
    if grid is None:return ()
    x,y,a=grid;segments=[]
    for i in range(len(y)-1):
        for j in range(len(x)-1):
            vertices=[(x[j],y[i],a[i,j]),(x[j+1],y[i],a[i,j+1]),
                      (x[j+1],y[i+1],a[i+1,j+1]),(x[j],y[i+1],a[i+1,j])]
            if any(not math.isfinite(p[2]) for p in vertices):continue
            for indices in ((0,1,2),(0,2,3)):
                tri=[vertices[k] for k in indices];hits=[]
                for u,w in zip(tri,tri[1:]+tri[:1]):
                    if (u[2]<level<=w[2]) or (w[2]<level<=u[2]):
                        f=(level-u[2])/(w[2]-u[2]);point=(float(u[0]+f*(w[0]-u[0])),float(u[1]+f*(w[1]-u[1])))
                        if point not in hits:hits.append(point)
                if len(hits)==2:segments.append(tuple(hits))
    return tuple(segments)

def render_view(view: DisplayView, path: str | Path, *, pixel_scale: float=1, presentation: str='full') -> Path:
    """Render without mutating the immutable source; full detail in PNG metadata."""
    from .rendering import render
    return render(view,path,pixel_scale=pixel_scale,presentation=presentation)

def export_view(view: DisplayView,directory: str|Path, *, distance_origin_xy_m: tuple[float,float]|None=None,
                render_scale: float=1) -> Path:
    """New directory only; raw null is explicit CSV token NULL, never zero."""
    v=checked(view);directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=False)
    try:
        v.to_json_file(directory/'view.json')
        metadata={'display_version':v.schema_version,'display_id':v.display_id,'scenario_ids':'|'.join(v.trace.scenario_ids),
            'run_id':v.trace.run_id,'model_version':v.trace.model_version,'source_version':v.trace.source_version,
            'crs_definition':v.trace.crs_definition,'quality_status':v.trace.quality_status,'metric':v.metric,'unit':v.unit,
            'input_version':v.trace.input_version,'origin':v.trace.origin,'height_m':v.height_m,'time_s':v.time_s,
            'capability':v.capability,'limitations':';'.join(v.reasons),'warnings':';'.join(v.trace.warnings),
            'threshold_basis':json.dumps([t.model_dump() for t in v.thresholds],ensure_ascii=False),
            'source_fingerprints':json.dumps([t.model_dump() for t in v.trace.fingerprints],ensure_ascii=False)}
        def write(name,rows,headers):
            meta={k:val for k,val in metadata.items() if k not in headers}
            with (directory/name).open('x',encoding='utf-8-sig',newline='') as f:
                w=csv.DictWriter(f,fieldnames=[*meta,*headers]);w.writeheader()
                for row in rows:w.writerow({**meta,**{k:'NULL' if row.get(k) is None else row[k] for k in headers}})
        write('samples.csv',[p.model_dump() for p in v.samples],['point_id','x_m','y_m','z_m','value','status'])
        write('series.csv',[p.model_dump() for p in v.series],['time_s','value','status'])
        write('table.csv',[r.model_dump() for r in v.table],['label','value','unit','meaning'])
        write('fn.csv',[dict(n=p[0],cumulative_frequency_a_inv=p[1]) for p in v.fn_points],['n','cumulative_frequency_a_inv'])
        if distance_origin_xy_m is not None:
            extents=sampled_threshold_extent(v,origin_xy_m=distance_origin_xy_m)
            write('sampled_threshold_distances.csv',extents,['threshold_id','threshold','unit','hit_count','maximum_sampled_distance_m','unknown_count','scope','basis'])
            with (directory/'distance_origin.json').open('x',encoding='utf-8') as f:
                json.dump({'origin_xy_m':distance_origin_xy_m,'crs_definition':v.trace.crs_definition},f,ensure_ascii=False)
        arrivals=sampled_arrivals(v)
        with (directory/'sampled_arrivals.json').open('x',encoding='utf-8') as f:json.dump(arrivals,f,ensure_ascii=False,indent=2,allow_nan=False)
        from .display_analysis import display_diagnostics
        diagnostics=display_diagnostics(v)
        with (directory/'display_diagnostics.json').open('x',encoding='utf-8') as f:json.dump(diagnostics,f,ensure_ascii=False,indent=2,allow_nan=False)
        if diagnostics['threshold_boundaries']:
            write('threshold_boundaries.csv',diagnostics['threshold_boundaries'],['threshold_id','value','unit','status','hit_ids','unknown_count'])
        if diagnostics['radial_samples']:
            write('radial_samples.csv',diagnostics['radial_samples'],['point_id','distance_m','effect_value','effect_unit','status'])
        with (directory/'details.html').open('x',encoding='utf-8') as f:
            f.write('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>结果详情/追溯信息</title><style>body{max-width:1100px;margin:30px auto;font-family:Microsoft YaHei}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><h1>'+html.escape(SYSTEM_NAME)+' · 结果详情/追溯信息</h1><p>源字段原精度保留；指纹是内容一致性记录，不是来源真实性签名。</p><h2>展示诊断</h2><pre>'+html.escape(json.dumps(diagnostics,ensure_ascii=False,indent=2))+'</pre><h2>来源、阈值依据、坐标、技术警告及完整原值</h2><pre>'+html.escape(v.model_dump_json(indent=2))+'</pre></html>')
        render_view(v,directory/'display.png',pixel_scale=render_scale)
        if DisplayView.from_json_file(directory/'view.json')!=v:raise ValueError('Display JSON readback mismatch')
        hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.iterdir() if p.is_file()}
        with (directory/'manifest.json').open('x',encoding='utf-8') as f:json.dump({'status':'complete','null_token':'NULL','files':hashes},f,indent=2)
        if any(hashlib.sha256((directory/n).read_bytes()).hexdigest()!=h for n,h in hashes.items()):raise ValueError('Export readback mismatch')
    except Exception as exc:
        with (directory/'FAILED.json').open('x',encoding='utf-8') as f:json.dump({'status':'failed','error':str(exc)},f,ensure_ascii=False)
        raise
    return directory

def write_gallery(view_directories: Sequence[Path], path: str|Path) -> Path:
    """Offline index only, not a new application UI or runtime solver."""
    path=Path(path);sections=[]
    for folder in view_directories:
        folder=Path(folder);manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
        if (folder/'FAILED.json').exists() or manifest['status']!='complete' or any(hashlib.sha256((folder/n).read_bytes()).hexdigest()!=h for n,h in manifest['files'].items()):
            raise DisplayError('artifact_integrity_error','gallery','Incomplete/changed export')
        relative=folder.relative_to(path.parent).as_posix();v=DisplayView.from_json_file(folder/'view.json')
        sections.append(f'<section><h2>{html.escape(v.display_id+" "+v.title)}</h2><a href="{html.escape(relative)}/details.html">结果详情/追溯信息</a> · <a href="{html.escape(relative)}/view.json">完整原值JSON</a><img src="{html.escape(relative)}/display.png" alt="{html.escape(v.title)}"></section>')
    with path.open('x',encoding='utf-8') as f:f.write('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>模块6结果展示</title><style>body{max-width:1200px;margin:30px auto;font-family:Microsoft YaHei,sans-serif}img{width:100%}section{margin:50px 0}p{line-height:1.7}</style><h1>'+html.escape(SYSTEM_NAME)+' · 模块6第一阶段展示样例</h1><p>真实模型结果／开发输入。不是工程风险批准。各图独立，不叠加不同事故风险或模型变体。</p>'+''.join(sections)+'</html>')
    return path
