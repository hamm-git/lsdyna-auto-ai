"""Parametric two-block LS-DYNA model, with explicit interface segment sets."""
import json
import math

DEFAULT={'width':10.,'depth':10.,'lowerHeight':10.,'upperHeight':10.,'divisions':2,
         'duration':.02,'loadMode':'displacement','compression':.01,'force':1000.}
MARKER='$ FENGZHUANG_MODEL '


def validate(model):
    if not isinstance(model,dict) or set(model)!=set(DEFAULT):raise ValueError('模型尺寸与加载字段不完整。')
    out={}
    for key in ('width','depth','lowerHeight','upperHeight','duration','compression','force'):
        value=model[key]
        if type(value) not in (int,float) or not math.isfinite(value) or value<=0:raise ValueError('尺寸、时间和加载幅值必须为正数。')
        out[key]=float(value)
    n=model['divisions']
    if any(not .001<=out[k]<=10000 for k in ('width','depth','lowerHeight','upperHeight')):raise ValueError('尺寸应在 0.001–10000 mm 范围内。')
    if type(n) is not int or not 1<=n<=8:raise ValueError('网格划分数应为 1–8 的整数。')
    if model['loadMode'] not in ('displacement','force'):raise ValueError('请选择位移加载或力加载。')
    if out['compression']>=min(out['lowerHeight'],out['upperHeight']):raise ValueError('压缩位移不能超过任一试块高度。')
    if not 1e-6<=out['duration']<=10:raise ValueError('加载总时间应在 1e-6 至 10 s 之间。')
    out.update(divisions=n,loadMode=model['loadMode'])
    return out


def geometry(model):
    m=validate(model);n=m['divisions'];stride=(n+1)**3
    nodes=[];elements=[];bottom=[];top=[];upper_segments=[];lower_segments=[]
    def nid(part,i,j,k):return part*stride+k*(n+1)**2+j*(n+1)+i+1
    for part in (0,1):
        height=m['lowerHeight'] if part==0 else m['upperHeight'];offset=0 if part==0 else m['lowerHeight']
        for k in range(n+1):
            for j in range(n+1):
                for i in range(n+1):
                    ident=nid(part,i,j,k)
                    nodes.append([i*m['width']/n,j*m['depth']/n,offset+k*height/n])
                    if part==0 and k==0:bottom.append(ident)
                    if part==1 and k==n:top.append(ident)
        for k in range(n):
            for j in range(n):
                for i in range(n):
                    corners=[nid(part,i+di,j+dj,k+dk) for di,dj,dk in ((0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1))]
                    elements.append([len(elements)+1,part+1,*corners])
        for j in range(n):
            for i in range(n):
                if part==0:lower_segments.append([nid(0,i,j,n),nid(0,i+1,j,n),nid(0,i+1,j+1,n),nid(0,i,j+1,n)])
                else:upper_segments.append([nid(1,i,j,0),nid(1,i,j+1,0),nid(1,i+1,j+1,0),nid(1,i+1,j,0)])
    return {'nodes':nodes,'elements':elements,'bottom':bottom,'top':top,'lower_segments':lower_segments,'upper_segments':upper_segments,'monitor':top[0]}


def render(data):
    from tools.compression_workbench import number
    m=validate(data['model']);g=geometry(m);duration=m['duration'];dt=duration/100
    materials=data['materials'];contact=data['contact']
    if not isinstance(materials,list) or len(materials)!=2:raise ValueError('需要两种试块材料。')
    if {contact['slave'],contact['master']}!={1,2} or any(type(contact[k]) is not int for k in ('slave','master')):raise ValueError('接触双方应为不同试块。')
    fs=number(contact['static'],0,2);fd=number(contact['dynamic'],0,fs)
    lines=['*KEYWORD',MARKER+json.dumps(m,sort_keys=True,separators=(',',':')),'*TITLE','Parametric elastic two-block compression (mm,N,s,t,MPa)',
           '*CONTROL_TERMINATION',f'{duration:.12g}',
           '*CONTROL_ENERGY','2,2,2,2','*DATABASE_BINARY_D3PLOT',f'{duration/20:.12g}']
    for key in ('GLSTAT','MATSUM','RCFORC','SPCFORC','NODOUT'):
        lines+=['*DATABASE_'+key,f'{dt:.12g}']
    lines+=['*DATABASE_HISTORY_NODE',str(g['monitor']),'*SECTION_SOLID','1,2']
    for i,material in enumerate(materials,1):
        rho=number(material['density'],1e-15,1e-6);young=number(material['young'],.001,1e7);nu=number(material['poisson'],-.99,.499)
        lines+=['*PART','Lower block' if i==1 else 'Upper block',f'{i},1,{i}','*MAT_ELASTIC',f'{i},{rho:.12g},{young:.12g},{nu:.12g}']
    lines+=['*NODE',*[f'{i},'+','.join(f'{x:.12g}' for x in p) for i,p in enumerate(g['nodes'],1)],'*ELEMENT_SOLID',*[','.join(map(str,e)) for e in g['elements']]]
    for sid,segments in ((101,g['upper_segments']),(102,g['lower_segments'])):
        lines+=['*SET_SEGMENT',str(sid),*[','.join(map(str,s)) for s in segments]]
    ids={2:101,1:102}
    lines+=['*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE',f'{ids[contact["slave"]]},{ids[contact["master"]]},0,0',f'{fs:.12g},{fd:.12g}','1,1','2']
    for sid,nodes in ((1,g['bottom']),(2,g['top'])):
        lines+=['*SET_NODE_LIST',str(sid),*[','.join(map(str,nodes[i:i+8])) for i in range(0,len(nodes),8)]]
    lines+=['*BOUNDARY_SPC_SET','1,0,1,1,1','*BOUNDARY_SPC_SET','2,0,1,1,0','*DEFINE_CURVE','1']
    for i in range(41):
        x=i/40;smooth=x**3*(10+x*(-15+6*x))
        value=-m['compression']*smooth if m['loadMode']=='displacement' else smooth
        lines.append(f'{duration*.8*x:.12g},{value:.12g}')
    lines.append(f'{duration:.12g},{-m["compression"] if m["loadMode"]=="displacement" else 1:.12g}')
    # Explicit stepping may cross ENDTIM; keep the final load defined beyond it.
    lines.append(f'{duration*2:.12g},{-m["compression"] if m["loadMode"]=="displacement" else 1:.12g}')
    if m['loadMode']=='displacement':lines+=['*BOUNDARY_PRESCRIBED_MOTION_SET','2,3,2,1,1']
    else:lines+=['*LOAD_NODE_SET',f'2,3,1,{-m["force"]/len(g["top"]):.12g}']
    lines+=['*END']
    return ('\n'.join(lines)+'\n').encode('ascii')


def preview(model=None):
    m=validate(model or DEFAULT);g=geometry(m)
    sides=((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7))
    faces={}
    for e in g['elements']:
        for side in sides:
            quad=[e[2+j]-1 for j in side];token=tuple(sorted(quad))
            if token in faces:faces[token]=None
            else:faces[token]=[e[1],*quad]
    shells=[q for q in faces.values() if q]
    return {'ok':True,'nodes':g['nodes'],'shells':shells,'meta':{'parts':{'1':'下试块','2':'上试块'},'model':m,'elements':len(g['elements'])}}


def post(model):
    m=validate(model)
    return {'node':geometry(m)['monitor'],'contact':1,'axis':'z','target':m['compression'] if m['loadMode']=='displacement' else None,
            'template':'parametric_compression','quasistatic':True}
