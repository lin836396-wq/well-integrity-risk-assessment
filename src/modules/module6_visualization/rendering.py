"""Human-reviewed static rendering. All modifications are display-only."""
from pathlib import Path
import math
import numpy as np
from .contracts import DisplayError
from .presentation import checked,plane_grid,contour_segments
from .display_analysis import display_diagnostics,DISTANCE_NAMES

class _ScaledDraw:
    """Scale logical drawing commands while keeping layout math unchanged.

    The renderer's geometry is expressed in logical pixels.  Drawing directly
    at a larger backing resolution preserves sharp text and lines when Qt later
    fits the image to a high-DPI viewport; it is not bitmap enlargement.
    """
    def __init__(self, draw, scale, fonts):
        self._draw=draw;self._scale=scale;self._fonts=fonts
    def _point(self,value):
        if isinstance(value,(tuple,list)):
            converted=[self._point(v) for v in value]
            return tuple(converted) if isinstance(value,tuple) else converted
        return value*self._scale if isinstance(value,(int,float,np.integer,np.floating)) else value
    def _kwargs(self,kwargs):
        result=dict(kwargs)
        if result.get('font') in self._fonts:result['font']=self._fonts[result['font']]
        if 'width' in result:result['width']=max(1,round(result['width']*self._scale))
        if 'stroke_width' in result:result['stroke_width']=max(1,round(result['stroke_width']*self._scale))
        return result
    def text(self,xy,text,**kwargs):return self._draw.text(self._point(xy),text,**self._kwargs(kwargs))
    def rectangle(self,xy,**kwargs):return self._draw.rectangle(self._point(xy),**self._kwargs(kwargs))
    def ellipse(self,xy,**kwargs):return self._draw.ellipse(self._point(xy),**self._kwargs(kwargs))
    def line(self,xy,**kwargs):return self._draw.line(self._point(xy),**self._kwargs(kwargs))

def render(view,path, *, pixel_scale=1, presentation='full'):
    from PIL import Image,ImageDraw,ImageFont,PngImagePlugin
    v=checked(view);d=display_diagnostics(v);path=Path(path)
    if path.exists():raise FileExistsError(path)
    if type(pixel_scale) not in (int,float) or not math.isfinite(pixel_scale) or pixel_scale<1 or pixel_scale>4:
        raise DisplayError('input_error','pixel_scale','pixel_scale must be within 1..4')
    if presentation not in ('full','screen'):
        raise DisplayError('input_error','presentation','presentation must be full or screen')
    font_path=Path('C:/Windows/Fonts/msyh.ttc')
    if not font_path.is_file():raise DisplayError('font_missing','font','Microsoft YaHei required')
    font_size,large_size=(24,34) if presentation=='screen' else (18,27)
    font=ImageFont.truetype(str(font_path),font_size);large=ImageFont.truetype(str(font_path),large_size)
    def wrap(text):
        lines=[]
        for raw in text.splitlines():
            line=''
            for c in raw:
                if font.getlength(line+c)>1140:lines.append(line);line=''
                line+=c
            lines.append(line)
        return lines
    labels={'minor_injury':'轻伤阈值','severe_injury':'重伤阈值','fatality':'死亡阈值'}
    table=[]
    for r in v.table:
        amount='未知' if r.value is None else f'{r.value:.6g}'
        threshold=next((t for t in v.thresholds if t.threshold_id==r.label),None)
        extra=f'（效应阈值 {threshold.value:.5g} {threshold.unit}，原M4输入）' if threshold else ''
        table.append(f'{labels.get(r.label,r.label)}：{amount} {r.unit} {extra}')
    notes=list(d['notes'])
    if v.capability=='unavailable':notes.extend(v.reasons)
    notes+=['数据来源：上游既有结果；完整来源、阈值依据、坐标及指纹见“结果详情/追溯信息”。']
    # Screen previews keep detailed limitations in the adjacent UI panel.  The
    # full export retains them in both pixels and metadata.
    lines=[] if presentation=='screen' else wrap('\n'.join(notes+table))
    logical_size=(1240,760 if presentation=='screen' else max(840,805+len(lines)*27))
    img=Image.new('RGB',(round(logical_size[0]*pixel_scale),round(logical_size[1]*pixel_scale)),'white')
    native_draw=ImageDraw.Draw(img)
    if pixel_scale==1:draw=native_draw
    else:
        hi_font=ImageFont.truetype(str(font_path),round(font_size*pixel_scale))
        hi_large=ImageFont.truetype(str(font_path),round(large_size*pixel_scale))
        draw=_ScaledDraw(native_draw,pixel_scale,{font:hi_font,large:hi_large})
    draw.text((40,24),v.title+' | '+d['capability_label'],font=large,fill='#173849')
    header=[f"场景：{', '.join(v.trace.scenario_ids)}    模型：{v.trace.model_version}",
        f"指标：{v.metric} [{v.unit}]    高度：{'不适用' if v.height_m is None else f'{v.height_m:g} m'}    时间：{'不适用' if v.time_s is None else f'{v.time_s:g} s'}",
        f"结果状态：{d['quality_label']}"+('；可能超出计算域（possibly_truncated）' if d['result_state']=='possibly_truncated' else '')]
    for i,text in enumerate(header):draw.text((40,75+i*29),text,font=font,fill='#334155')
    if v.receptor_id:
        xyz=', '.join(f'{n:g}' for n in v.receptor_xyz_m)
        draw.text((40,165),f'受体：{v.receptor_id}；全局坐标 XYZ=({xyz}) m',font=font,fill='#173849')
    left,top,right,bottom=120.,230.,1000.,665.
    def axes(xmin,xmax,ymin,ymax,xlabel,ylabel,*,equal=False,log=False):
        nonlocal left,top,right,bottom
        if log:
            if min(xmin,ymin)<=0:raise DisplayError('log_domain','plot','Log coordinates require positive values')
            xmin,xmax,ymin,ymax=map(math.log10,(xmin,xmax,ymin,ymax))
        if xmin==xmax:xmin-=.5;xmax+=.5
        if ymin==ymax:ymin-=.5;ymax+=.5
        if equal:
            scale=min((right-left)/(xmax-xmin),(bottom-top)/(ymax-ymin));cx=(left+right)/2;cy=(top+bottom)/2
            w=(xmax-xmin)*scale;h=(ymax-ymin)*scale;left,right=cx-w/2,cx+w/2;top,bottom=cy-h/2,cy+h/2
        def pos(x,y):
            if log:x,y=math.log10(x),math.log10(y)
            return (left+(x-xmin)/(xmax-xmin)*(right-left),bottom-(y-ymin)/(ymax-ymin)*(bottom-top))
        draw.rectangle((left,top,right,bottom),outline='#64748b')
        for which,lo,hi in (('x',xmin,xmax),('y',ymin,ymax)):
            ticks=list(range(math.ceil(lo),math.floor(hi)+1)) if log else np.linspace(lo,hi,5)
            if len(ticks)==0:ticks=[lo,hi]
            for tick in ticks:
                value=10.**tick if log else tick;label=f'{value:.4g}'
                if which=='x':
                    px=left+(tick-lo)/(hi-lo)*(right-left);draw.text((px-font.getlength(label)/2,bottom+10),label,font=font,fill='#334155')
                else:
                    py=bottom-(tick-lo)/(hi-lo)*(bottom-top);draw.text((left-14-font.getlength(label),py-12),label,font=font,fill='#334155')
        draw.text((390,715),xlabel,font=font,fill='#173849');draw.text((120,202),ylabel,font=font,fill='#173849')
        return pos
    def color(value,lo,hi):
        if value is None:return (180,185,190)
        if v.display_id=='D34':return (231,236,240) if value==0 else (206,78,51)
        f=0 if hi==lo else min(1,max(0,(value-lo)/(hi-lo)));palette=((23,40,89),(24,139,161),(73,183,130),(236,212,89),(189,48,42));k=min(3,int(f*4));w=f*4-k
        return tuple(round(palette[k][i]*(1-w)+palette[k+1][i]*w) for i in range(3))
    def dot(q,fill,r=5):draw.ellipse((q[0]-r,q[1]-r,q[0]+r,q[1]+r),fill=fill,outline='#111827',width=1)
    if v.capability=='unavailable':draw.text((120,325),'当前结果无法展示；原因见下方。',font=large,fill='#9d3030')
    elif v.display_id=='D4' and v.samples:
        radial=d['radial_samples'];known=[r for r in radial if r['effect_value'] is not None]
        vals=[r['effect_value'] for r in known]+[t.value for t in v.thresholds]
        xmax=max((r['distance_m'] for r in radial),default=1.)
        pos=axes(0,xmax*1.15 if xmax else 1,0,max(vals,default=1)*1.12,DISTANCE_NAMES[v.m4_distance_reference.consequence_type],v.unit+'（仅离散效应点）')
        for t in v.thresholds:
            draw.line((pos(0,t.value),pos(xmax*1.15 if xmax else 1,t.value)),fill='#ca9a77',width=1)
        for row in known:
            p=pos(row['distance_m'],row['effect_value']);dot(p,'#16749a',6)
            draw.text((p[0]+8,p[1]-28),f"{row['distance_m']:.5g} m / {row['effect_value']:.5g} {v.unit}",font=font,fill='#173849')
        draw.text((120,180),'离散效应点不连线；水平线仅为各自登记阈值',font=font,fill='#334155')
    elif v.samples:
        xs=[p.x_m for p in v.samples];ys=[p.y_m for p in v.samples]
        bounds=d['focus_bounds_xy_m'] or (min(xs),max(xs),min(ys),max(ys));xmin,xmax,ymin,ymax=bounds
        grid=plane_grid(v)
        full_plane_grid=grid is not None and min(len(grid[0]),len(grid[1]))>=2
        pos=axes(xmin,xmax,ymin,ymax,'全局X [m]','全局Y [m]（局部坐标，无GIS底图）',equal=full_plane_grid)
        vals=[p.value for p in v.samples if p.value is not None];lo=min(vals,default=0);hi=max(vals,default=0)
        if full_plane_grid:
            xa,ya,a=grid;xe=np.r_[xa[0],(xa[:-1]+xa[1:])/2,xa[-1]];ye=np.r_[ya[0],(ya[:-1]+ya[1:])/2,ya[-1]]
            for i,j in np.ndindex(a.shape):
                x0,x1=max(xe[j],xmin),min(xe[j+1],xmax);y0,y1=max(ye[i],ymin),min(ye[i+1],ymax)
                if x1<=x0 or y1<=y0:continue
                p0=pos(x0,y1);p1=pos(x1,y0);draw.rectangle((*p0,*p1),fill=color(None if np.isnan(a[i,j]) else a[i,j],lo,hi))
            levels=[t.value for t in v.thresholds]
            if v.display_id=='D5I' and not levels and hi>lo:levels=list(np.linspace(lo,hi,7)[1:-1])
            if v.display_id!='D34':
                for k,level in enumerate(levels):
                    for a0,a1 in contour_segments(v,float(level)):
                        if all(xmin<=p[0]<=xmax and ymin<=p[1]<=ymax for p in (a0,a1)):draw.line((pos(*a0),pos(*a1)),fill='white',width=2)
                    draw.text((1040,500+23*k),f'线 {level:.3g}',font=font,fill='#334155')
        else:
            for p in v.samples:dot(pos(p.x_m,p.y_m),color(p.value,lo,hi))
        for p in v.samples:
            if not(xmin<=p.x_m<=xmax and ymin<=p.y_m<=ymax):continue
            q=pos(p.x_m,p.y_m)
            if v.display_id=='D5I':
                dot(q,'white' if p.value is not None else '#acb5be',5)
            if p.value is None:draw.line((q[0]-4,q[1]-4,q[0]+4,q[1]+4),fill='#111827',width=2)
        for m in v.markers:
            if xmin<=m.x_m<=xmax and ymin<=m.y_m<=ymax:
                q=pos(m.x_m,m.y_m);draw.rectangle((q[0]-5,q[1]-5,q[0]+5,q[1]+5),outline='black',width=2)
                draw.text((min(q[0]+10,820),q[1]+9),m.label,font=font,fill='#111827',stroke_width=1,stroke_fill='white')
        if v.display_id=='D34':
            for k,(value,label) in enumerate(((0,'0 未进入可燃范围'),(1,'1 进入可燃范围'),(None,'未知'))):
                draw.rectangle((1015,275+k*65,1040,300+k*65),fill=color(value,0,1))
                draw.text((1015,307+k*65),label,font=font,fill='#334155')
        else:
            for k in range(200):draw.line((1045,260+k,1065,260+k),fill=color(hi-(hi-lo)*k/199,lo,hi))
            draw.text((1035,230),f'{hi:.4g}',font=font,fill='#334155');draw.text((1035,468),f'{lo:.4g} {v.unit}',font=font,fill='#334155')
    elif v.series:
        vals=[r.value for r in v.series if r.value is not None]+[t.value for t in v.thresholds]
        pos=axes(v.series[0].time_s,v.series[-1].time_s,0,max(vals,default=1)*1.12,'输出采样时间 [s]',v.unit)
        previous=None
        for p in v.series:
            if p.value is None:previous=None;continue
            q=pos(p.time_s,p.value)
            if previous is not None:draw.line((previous,q),fill='#16749a',width=2)
            dot(q,'#16749a',4);previous=q
        for t in v.thresholds:draw.line((pos(v.series[0].time_s,t.value),pos(v.series[-1].time_s,t.value)),fill='#ca7d66',width=2)
        for k,row in enumerate(d['arrivals']):
            if row['first_sampled_hit_s'] is None:continue
            x,_=pos(row['first_sampled_hit_s'],0);draw.line((x,top,x,bottom),fill='#308766',width=2)
            draw.text((min(x+8,770),top+12+26*k),f"首次采样命中 {row['first_sampled_hit_s']:g} s",font=font,fill='#24694f')
    elif v.display_id=='D5S':
        positives=d['positive_fn_points'];allx=[n for n,f in positives]+[p[0] for p in v.fn_controls];ally=[f for n,f in positives]+[p[k] for p in v.fn_controls for k in (1,2)]
        if allx and ally:
            pos=axes(10**math.floor(math.log10(min(allx))),10**math.ceil(math.log10(max(allx))),10**math.floor(math.log10(min(ally))),10**math.ceil(math.log10(max(ally))),'死亡人数 N（对数）','累计频率 F(≥N) [1/a]（对数）',log=True)
            for k,col in ((1,'#d89026'),(2,'#b94439')):
                if len(v.fn_controls)>1:draw.line([pos(p[0],p[k]) for p in v.fn_controls],fill=col,width=2)
            for n,f in positives:dot(pos(n,f),'#16749a',6)
            if len(positives)>=2:
                for (n0,f0),(n1,f1) in zip(positives,positives[1:]):draw.line((pos(n0,f0),pos(n0,f1),pos(n1,f1)),fill='#16749a',width=2)
            draw.text((120,180),'蓝点：原F–N正值；橙/红线：已登记判据；零值不入对数坐标',font=font,fill='#334155')
        else:draw.text((120,330),'没有可进入对数坐标的正值数据或登记判据',font=large,fill='#334155')
    else:
        draw.text((120,270),'仅原始数值表，不生成连续二维场',font=large,fill='#173849')
        for i,row in enumerate(table):draw.text((120,355+i*55),row,font=large,fill='#16749a')
    for i,line in enumerate(lines):draw.text((40,775+i*27),line,font=font,fill='#9d3030' if '可能延伸' in line else '#334155')
    info=PngImagePlugin.PngInfo();info.add_itxt('Description',v.model_dump_json())
    import json
    info.add_itxt('DisplayDiagnostics',json.dumps(d,ensure_ascii=False,allow_nan=False))
    with path.open('xb') as f:img.save(f,format='PNG',pnginfo=info,dpi=(96*pixel_scale,96*pixel_scale))
    return path
