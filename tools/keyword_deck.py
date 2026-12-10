"""Lossless keyword inspection and focused material/contact edits.

This is a structural reader, not a replacement for the LS-DYNA keyword checker.
Unknown cards remain untouched. Includes must be supplied as a local file bundle.
"""
from collections import Counter
from hashlib import sha256
import difflib
import math
from pathlib import PurePosixPath
import re

MAX_BYTES = 128 * 1024 * 1024
MAX_PREVIEW_BYTES = 64 * 1024 * 1024
FLOAT = re.compile(r'^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?$')
FACES = ((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7))


def blocks(text):
    if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_BYTES:
        raise ValueError('K 文件大小超过 128 MiB，或文件内容无效。')
    lines = text.splitlines(keepends=True)
    result = []
    for i,line in enumerate(lines):
        m = re.match(r'^\s*(\*[^\s,$]+)', line)
        if m:
            if result:
                result[-1]['end'] = i
            result.append({'key':m[1].upper(),'start':i,'end':len(lines)})
    if not result:
        raise ValueError('文件中没有 LS-DYNA 关键字。')
    for b in result:
        b['data'] = [i for i in range(b['start']+1,b['end']) if lines[i].strip() and not lines[i].lstrip().startswith('$')]
    return lines,result


def fields(line, width=10):
    raw = line.split('$',1)[0].rstrip('\r\n')
    if ',' in raw:
        return [s.strip() for s in raw.split(',')]
    return [raw[i:i+width].strip() for i in range(0,len(raw),width)]


def number(value):
    value = str(value).strip()
    if not FLOAT.fullmatch(value):
        raise ValueError('当前卡片含参数表达式，不能直接按数值编辑。请使用原始关键字编辑。')
    result = float(value.replace('D','E').replace('d','e'))
    if not math.isfinite(result):
        raise ValueError('字段必须是有限数值。')
    return result


def _numeric_data(lines,b):
    rows=b['data'][:]
    contact_id=b['key'].startswith('*CONTACT_') and b['key'].endswith('_ID')
    if (b['key'].endswith('_TITLE') or contact_id) and rows:
        rows=rows[1:]
    return rows


def inspect(text, with_mesh=True):
    lines, cards=blocks(text)
    errors=[]; warnings=[]; materials=[]; contacts=[]; velocities=[]; boundaries=[]; controls=[]; parts={}; sections=set(); mids=set(); nodes={}; solids=[]; shells=[]
    counts=Counter(b['key'] for b in cards)
    if not any(b['key'].startswith('*KEYWORD') for b in cards):errors.append('主文件缺少 *KEYWORD。')
    if '*END' not in counts:errors.append('主文件缺少 *END。')
    long_ids=any(b['key'].startswith('*KEYWORD') and 'LONG' in lines[b['start']].upper() for b in cards)
    iw=10 if long_ids else 8
    all_elements=set()
    for index,b in enumerate(cards):
        key=b['key']; rows=_numeric_data(lines,b)
        try:
            if key.startswith('*INCLUDE'):
                errors.append('存在未展开的 include。请同时选择主文件和全部包含文件。')
            elif key=='*NODE':
                for row in rows:
                    line=lines[row].split('$',1)[0]
                    f=[s.strip() for s in line.split(',')] if ',' in line else [line[:iw],line[iw:iw+16],line[iw+16:iw+32],line[iw+32:iw+48]]
                    if len(f)<4:raise ValueError('节点字段不足')
                    nid=int(number(f[0])); xyz=[number(v) for v in f[1:4]]
                    if nid in nodes:errors.append(f'节点编号 {nid} 重复。')
                    nodes[nid]=xyz
            elif key in ('*ELEMENT_SOLID','*ELEMENT_SHELL'):
                cursor=0
                while cursor<len(rows):
                    row=rows[cursor];cursor+=1
                    f=fields(lines[row],iw)
                    while f and not f[-1]:f.pop()
                    if key=='*ELEMENT_SOLID' and len(f)==2:
                        if cursor>=len(rows):raise ValueError('双行实体单元缺少节点连接行')
                        connectivity=fields(lines[rows[cursor]],iw);cursor+=1
                        while connectivity and not connectivity[-1]:connectivity.pop()
                        if len(connectivity) not in (8,10):raise ValueError('双行实体单元节点字段数不受支持')
                        if len(connectivity)==10 and any(number(v)!=0 for v in connectivity[8:]):
                            raise ValueError('暂不支持带非零 N9/N10 的高阶实体单元预览与结构校验')
                        f+=connectivity[:8]
                    needed=10 if key=='*ELEMENT_SOLID' else 6
                    if len(f)<needed:raise ValueError('单元字段不足或采用未支持的多行格式')
                    numeric=[number(v) for v in f[:needed]]
                    if any(v!=int(v) for v in numeric):raise ValueError('单元及节点编号必须为整数')
                    values=[int(v) for v in numeric]
                    if values[0] in all_elements:errors.append(f'单元编号 {values[0]} 重复。')
                    all_elements.add(values[0]);(solids if key=='*ELEMENT_SOLID' else shells).append(values)
            elif key.startswith('*MAT_') and not key.startswith('*MAT_ADD') and rows:
                f=fields(lines[rows[0]])
                mid=int(number(f[0]));mids.add(mid)
                kind=key.removesuffix('_TITLE')
                elastic=kind in ('*MAT_ELASTIC','*MAT_001','*MAT_PIECEWISE_LINEAR_PLASTICITY','*MAT_024') and len(f)>=4
                johnson=kind in ('*MAT_JOHNSON_COOK','*MAT_015') and len(f)>=5
                editable=elastic or johnson
                item={'block':index,'key':key,'id':mid,'editable':editable}
                if elastic:
                    item.update(density=number(f[1]),young=number(f[2]),poisson=number(f[3]))
                    item['editableFields']=['density','young','poisson']
                elif johnson:
                    item.update(density=number(f[1]),shear=number(f[2]),young=number(f[3]),poisson=number(f[4]))
                    item['editableFields']=['density','shear']
                    item['editNote']='JC 三维实体使用剪切模量 G 与 EOS。此处仅支持密度、G；E、泊松比及塑性、损伤、EOS 参数保留。'
                materials.append(item)
            elif key.startswith('*SECTION_') and rows:
                sections.add(int(number(fields(lines[rows[0]])[0])))
            elif key in ('*PART','*PART_TITLE'):
                if len(b['data'])>=2:
                    f=fields(lines[b['data'][1]])
                    pid,sid,mid=[int(number(v)) for v in f[:3]]
                    parts[pid]={'name':lines[b['data'][0]].strip(),'section':sid,'material':mid}
            elif key=='*BOUNDARY_SPC_SET' and rows:
                # Only a single explicit set per keyword block is safe to target.
                if len(rows)==1:
                    f=fields(lines[rows[0]])
                    if len(f)<5:raise ValueError('边界卡字段不足')
                    sid_value=number(f[0]);cid_value=number(f[1] or 0)
                    if sid_value!=int(sid_value) or cid_value!=int(cid_value):raise ValueError('边界集合或坐标系编号必须为整数')
                    sid=int(sid_value);cid=int(cid_value)
                    xyz=[number(v or 0) for v in f[2:5]]
                    if sid<=0 or any(v not in (0,1) for v in xyz):raise ValueError('边界集合编号或平动约束不是受支持的数值')
                    boundaries.append({'block':index,'key':key,'id':sid,'coordinateSystem':cid,'fix_x':xyz[0],'fix_y':xyz[1],'fix_z':xyz[2],
                                       'editable':True,'editableFields':['fix_x','fix_y','fix_z'],
                                       'editNote':'1 固定、0 释放；方向按该卡 CID 坐标系，节点集合及转动自由度不变。'})
                else:warnings.append(f'{key} 第 {b["start"]+1} 行含多行边界，暂不支持自动修改。')
            elif key=='*CONTROL_TERMINATION' and rows:
                f=fields(lines[rows[0]])
                if not f or not f[0]:raise ValueError('终止时间为空')
                endtime=number(f[0])
                if endtime<=0:raise ValueError('终止时间必须为正数')
                controls.append({'block':index,'key':key,'endtime':endtime,'editable':True,'editableFields':['endtime'],
                                 'editNote':'仅更改 ENDTIM；应核对加载曲线、输出频率及其他终止条件。'})
            elif key=='*INITIAL_VELOCITY_GENERATION' and rows:
                f=fields(lines[rows[0]])
                if len(f)<6:raise ValueError('初始速度字段不足')
                entity=int(number(f[0]));styp=int(number(f[1]));omega=number(f[2] or 0)
                vector=[number(v or 0) for v in f[3:6]]
                phase_fields=fields(lines[rows[1]]) if len(rows)>1 else []
                phase=number(phase_fields[6] or 0) if len(phase_fields)>6 else 0
                velocities.append({'block':index,'key':key,'partId':entity,'styp':styp,'omega':omega,
                                   'vx':vector[0],'vy':vector[1],'vz':vector[2],'speed':math.sqrt(sum(v*v for v in vector)),
                                   'scale':1.,'editable':entity>0 and styp==2 and omega==0 and phase==0,
                                   'editableFields':['scale'],'editNote':'倍率同时缩放 VX/VY/VZ，保留方向、单位及其它字段；仅支持单部件、无转动的普通初始平动速度。'})
            elif key=='*INITIAL_VELOCITY_RIGID_BODY' and len(rows)==1:
                f=fields(lines[rows[0]])
                if len(f)<8:raise ValueError('刚体初始速度卡字段不足')
                pid_value=number(f[0]);coordinate=number(f[7] or 0)
                if pid_value!=int(pid_value) or coordinate!=int(coordinate):raise ValueError('刚体或坐标系编号必须为整数')
                vector=[number(v or 0) for v in f[1:4]]
                velocities.append({'block':index,'key':key,'partId':int(pid_value),'coordinateSystem':int(coordinate),
                                   'vx':vector[0],'vy':vector[1],'vz':vector[2],'speed':math.sqrt(sum(v*v for v in vector)),
                                   'editable':pid_value>0 and coordinate==0,'editableFields':['vx','vy','vz'],
                                   'editNote':'修改全局平动速度分量，保留刚体编号、旋转速度及坐标系；仅对已识别刚体及全局坐标开放。'})
            elif key.removesuffix('_ID').removesuffix('_TITLE') in ('*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE','*CONTACT_AUTOMATIC_SINGLE_SURFACE','*CONTACT_ERODING_SURFACE_TO_SURFACE','*CONTACT_ERODING_SINGLE_SURFACE'):
                if len(rows)>=2:
                    f=fields(lines[rows[1]])
                    item={'block':index,'key':key,'static':number(f[0]) if f[0] else 0.,'dynamic':number(f[1]) if len(f)>1 and f[1] else 0.,'editable':True}
                    if key.endswith(('_ID','_TITLE')):item['id']=int(number(fields(lines[b['data'][0]])[0]))
                    contacts.append(item)
        except (ValueError,IndexError) as exc:
            # Parameterized/unsupported cards remain intact and require native checking.
            message=f'{key} 第 {b["start"]+1} 行未完全解析：{exc}'
            if key in ('*NODE','*ELEMENT_SOLID','*ELEMENT_SHELL','*PART','*PART_TITLE'):errors.append(message)
            else:warnings.append(message)
    if not nodes:errors.append('没有可解析的 *NODE 节点。')
    if not solids and not shells:errors.append('没有可解析的实体或壳单元。')
    if (solids or shells) and not parts:
        errors.append('文件含有网格节点和单元，但没有 *PART 部件定义；它可能只是网格文件，不能单独作为完整计算模型。请选择含部件、材料和控制卡的 K 主文件；如主文件通过 *INCLUDE 引用网格，请同时选择完整文件夹。')
    for element in solids+shells:
        if parts and element[1] not in parts:errors.append(f'单元 {element[0]} 引用了不存在的部件 {element[1]}。')
        missing=[n for n in element[2:] if n and n not in nodes]
        if missing:errors.append(f'单元 {element[0]} 缺少节点 {missing[:8]}。')
    for pid,p in parts.items():
        if p['material'] not in mids:errors.append(f'部件 {pid} 缺少材料 {p["material"]}。')
        if p['section'] not in sections:errors.append(f'部件 {pid} 缺少截面 {p["section"]}。')
    for velocity in velocities:
        if velocity['partId'] not in parts or sum(v['partId']==velocity['partId'] for v in velocities)>1:
            velocity['editable']=False
        if velocity['key']=='*INITIAL_VELOCITY_RIGID_BODY' and velocity['partId'] in parts:
            mid=parts[velocity['partId']]['material']
            if not any(m['id']==mid and m['key'].removesuffix('_TITLE')=='*MAT_RIGID' for m in materials):velocity['editable']=False
    for boundary in boundaries:
        if len(boundaries)!=counts['*BOUNDARY_SPC_SET'] or sum(v['id']==boundary['id'] for v in boundaries)>1:
            boundary['editable']=False
    if len(controls)!=counts['*CONTROL_TERMINATION'] or len(controls)>1:
        for control in controls:control['editable']=False
    warnings.append('此检查覆盖节点、单元、部件、材料和截面的基本引用；完整卡片合法性、单位体系与物理适用性仍需原生求解器及工程核查。')
    result={'ok':not errors,'errors':list(dict.fromkeys(errors))[:50],'warnings':list(dict.fromkeys(warnings))[:30],
            'counts':{'nodes':len(nodes),'solids':len(solids),'shells':len(shells),'parts':len(parts),'materials':len(materials),'keywords':len(cards)},
            'materials':materials,'contacts':contacts,'velocities':velocities,'boundaries':boundaries,'controls':controls,'parts':[{'id':pid,**value} for pid,value in parts.items()],
            'keywords':[{'block':i,'key':b['key'],'line':b['start']+1,'lines':b['end']-b['start']} for i,b in enumerate(cards)]}
    if with_mesh and len(text.encode('utf-8'))>MAX_PREVIEW_BYTES:
        result['warnings'].append('模型较大，网页暂不绘制网格；可使用 LS-PrePost 查看完整模型。')
        result['mesh']={'ok':False,'nodes':[],'shells':[],'meta':{'parts':{str(k):v['name'] for k,v in parts.items()},'meshVersion':2,'previewUnavailable':'模型较大，请在 LS-PrePost 查看。'}}
    elif with_mesh:
        order=list(nodes); position={nid:i for i,nid in enumerate(order)}
        surface={}
        for e in solids:
            unique=list(dict.fromkeys(n for n in e[2:] if n))
            faces=FACES if len(unique)==8 else ((0,2,1),(0,1,3),(1,2,3),(2,0,3)) if len(unique)==4 else ()
            for face in faces:
                quad=[unique[j] for j in face]
                if len(quad)==3:quad.append(quad[-1])
                token=tuple(sorted(set(quad)))
                if token in surface:surface[token]=None
                else:surface[token]=[e[1],*quad]
        quads=[q for q in surface.values() if q]+[[e[1],*e[2:6]] for e in shells]
        valid=[q for q in quads if all(n in position for n in q[1:])]
        # Dropping every nth face leaves holes in an otherwise closed surface.
        # Keep the complete boundary; rendering can omit dense wireframe lines.
        preview=valid
        used=list(dict.fromkeys(n for q in preview for n in q[1:]));pos={nid:i for i,nid in enumerate(used)}
        result['mesh']={'ok':True,'nodes':[nodes[n] for n in used], 'shells':[[q[0],*[pos[n] for n in q[1:]]] for q in preview],
                        'meta':{'parts':{str(k):v['name'] for k,v in parts.items()},'meshVersion':2,'previewSampled':False,'surfaceFaces':len(valid)}}
    return result


def _replace_fields(line, changes):
    newline='\r\n' if line.endswith('\r\n') else '\n' if line.endswith('\n') else ''
    original=line.rstrip('\r\n'); main,sep,comment=original.partition('$')
    if ',' in main:
        values=main.split(',')
        for index,value in changes.items():
            while len(values)<=index:values.append('')
            values[index]=f'{value:.12g}'
        main=','.join(values)
    else:
        values=[main[i:i+10] for i in range(0,len(main),10)]
        for index,value in changes.items():
            while len(values)<=index:values.append(' '*10)
            formatted=next((f'{value:.{precision}g}' for precision in range(10,0,-1) if len(f'{value:.{precision}g}')<=10),None)
            if formatted is None:raise ValueError('数值无法写入原始 10 列字段。')
            values[index]=formatted.rjust(10)
        main=''.join(values)
    return main+(sep+comment if sep else '')+newline


def edit(text, edits, with_mesh=True):
    lines,cards=blocks(text)
    before=inspect(text,False)
    allowed={m['block']:m for m in before['materials'] if m['editable']}
    allowed.update({c['block']:c for c in before['contacts'] if c['editable']})
    allowed.update({c['block']:c for c in before['velocities'] if c['editable']})
    allowed.update({c['block']:c for c in before['boundaries'] if c['editable']})
    allowed.update({c['block']:c for c in before['controls'] if c['editable']})
    touched=set();applied=[];diff_rows=[]
    if not isinstance(edits,list) or len(edits)>100:raise ValueError('每次最多修改 100 张卡片。')
    for item in edits:
        if not isinstance(item,dict):raise ValueError('修改项必须是卡片对象。')
        index=item.get('block')
        if type(index) is not int or index not in allowed or index in touched:raise ValueError('卡片不可编辑或被重复指定。')
        touched.add(index);b=cards[index];rows=_numeric_data(lines,b)
        if b['key'].startswith('*MAT'):
            original=allowed[item['block']]
            if original.get('editableFields')==['density','shear']:
                if any(item.get(key,original[key])!=original[key] for key in ('young','poisson')):
                    raise ValueError('JC 卡片此处仅支持密度与剪切模量 G，不能单独修改 E 或泊松比。')
                values={key:number(item.get(key,original[key])) for key in ('density','shear')}
                if min(values.values())<=0:raise ValueError('材料密度与剪切模量必须为正。')
                layout=((1,'density'),(2,'shear'))
            else:
                values={key:number(item[key]) for key in ('density','young','poisson')}
                if values['density']<=0 or values['young']<=0 or not -1<values['poisson']<.5:raise ValueError('材料的密度、弹性模量或泊松比无效。')
                layout=((1,'density'),(2,'young'),(3,'poisson'))
            changes={index:values[key] for index,key in layout if values[key]!=original[key]};row=rows[0]
            field_names=dict(layout);kind='material';target=original['id']
        elif b['key']=='*BOUNDARY_SPC_SET':
            original=allowed[index];values={key:number(item.get(key,original[key])) for key in ('fix_x','fix_y','fix_z')}
            if any(v not in (0,1) for v in values.values()):raise ValueError('边界平动自由度只能为 0（释放）或 1（固定）。')
            layout=((2,'fix_x'),(3,'fix_y'),(4,'fix_z'))
            changes={column:values[key] for column,key in layout if values[key]!=original[key]}
            row=rows[0];field_names=dict(layout);kind='boundary';target=original['id']
        elif b['key']=='*CONTROL_TERMINATION':
            original=allowed[index];value=number(item.get('endtime',original['endtime']))
            if not 0<value<=1e12:raise ValueError('终止时间必须为正数且不超过 1e12。')
            changes={0:value} if value!=original['endtime'] else {}
            row=rows[0];field_names={0:'endtime'};kind='control';target=None
        elif b['key']=='*INITIAL_VELOCITY_GENERATION':
            factor=number(item.get('scale',1))
            if not 0<factor<=1000:raise ValueError('速度倍率必须大于 0 且不超过 1000。')
            original=allowed[index]
            if original['speed']==0 and factor!=1:raise ValueError('原始平动速度为零，按倍数修改不能产生非零速度。')
            changes={i:original[key]*factor for i,key in ((3,'vx'),(4,'vy'),(5,'vz')) if original[key]*factor!=original[key]}
            row=rows[0]
            field_names={3:'vx',4:'vy',5:'vz'};kind='velocity';target=original['partId']
        elif b['key']=='*INITIAL_VELOCITY_RIGID_BODY':
            original=allowed[index];values={key:number(item.get(key,original[key])) for key in ('vx','vy','vz')}
            layout=((1,'vx'),(2,'vy'),(3,'vz'))
            changes={column:values[key] for column,key in layout if values[key]!=original[key]}
            row=rows[0];field_names=dict(layout);kind='velocity';target=original['partId']
        else:
            fs,fd=number(item['static']),number(item['dynamic'])
            if not 0<=fd<=fs<=2:raise ValueError('摩擦系数应满足 0 ≤ 动摩擦 ≤ 静摩擦 ≤ 2。')
            changes={index:value for index,key,value in ((0,'static',fs),(1,'dynamic',fd)) if value!=allowed[item['block']][key]};row=rows[1]
            field_names={0:'static',1:'dynamic'};kind='contact';target=allowed[index].get('id')
        original_line=lines[row];before_fields=fields(original_line);lines[row]=_replace_fields(original_line,changes);after_fields=fields(lines[row])
        if original_line!=lines[row]:diff_rows.append((row+1,original_line,lines[row]))
        changed=[]
        for column in sorted(changes):
            old=number(before_fields[column] or 0) if column<len(before_fields) else 0
            new=number(after_fields[column] or 0)
            if old!=new:changed.append({'field':field_names[column],'before':old,'after':new})
        if changed:applied.append({'block':index,'keyword':b['key'],'line':row+1,'kind':kind,'target':target,'fields':changed})
    updated=''.join(lines)
    report=inspect(updated,with_mesh)
    if report['errors']:raise ValueError('修改后结构检查失败：'+'；'.join(report['errors'][:5]))
    if len(text.encode('utf-8'))>MAX_PREVIEW_BYTES:
        diff='--- original.k\n+++ edited.k\n'+''.join(f'@@ -{row},1 +{row},1 @@\n-'+old.rstrip('\r\n')+'\n+'+new.rstrip('\r\n')+'\n' for row,old,new in diff_rows)
    else:diff=''.join(difflib.unified_diff(text.splitlines(True),updated.splitlines(True),fromfile='original.k',tofile='edited.k'))
    report.update(text=updated,diff=diff)
    report['plan']={'version':1,'inputSha256':sha256(text.encode('utf-8')).hexdigest(),
                    'outputSha256':sha256(updated.encode('utf-8')).hexdigest(),'changes':applied}
    return report


def flatten(files, root):
    """Resolve explicit relative *INCLUDEs from uploaded files, never host paths."""
    if not isinstance(files,dict) or any(not isinstance(t,str) for t in files.values()):raise ValueError('文件集合必须包含文本文件。')
    def name(raw):
        p=PurePosixPath(str(raw).replace('\\','/'))
        if p.is_absolute() or ':' in str(p) or not p.parts:raise ValueError('包含文件路径必须位于上传文件集合中。')
        clean=[]
        for piece in p.parts:
            if piece=='..':
                if not clean:raise ValueError('包含文件路径越出了上传文件集合。')
                clean.pop()
            else:clean.append(piece)
        return '/'.join(clean)
    bundle={name(p):t for p,t in files.items()}
    if len(bundle)>200 or sum(len(t.encode('utf-8')) for t in bundle.values())>MAX_BYTES:raise ValueError('文件集合超过 200 个文件或 128 MiB。')
    root=name(root)
    if root not in bundle:raise ValueError('未找到选中的主文件。')
    def expand(filename,stack):
        if filename in stack or len(stack)>24:raise ValueError('包含文件循环引用或层级过深。')
        if filename not in bundle:raise ValueError('缺少包含文件：'+filename)
        lines,cards=blocks(bundle[filename]);result=[]
        for b in cards:
            key=b['key']
            if key=='*INCLUDE':
                for row in b['data']:
                    target=lines[row].strip().strip('"')
                    relative=name(str(PurePosixPath(filename).parent/target.replace('\\','/')))
                    result+=['$ begin include '+relative+'\n',expand(relative,stack+[filename]),'$ end include '+relative+'\n']
            elif key.startswith('*INCLUDE'):raise ValueError(key+' 暂不支持自动展开，请先使用原生前处理器导出完整 K 文件。')
            elif key not in ('*KEYWORD','*END'):
                result+=lines[b['start']:b['end']]
        return ''.join(result).rstrip('\r\n')+'\n'
    if len(bundle)==1 and not any(b['key'].startswith('*INCLUDE') for b in blocks(bundle[root])[1]):
        return bundle[root]
    output='*KEYWORD\n'+expand(root,[])+'*END\n'
    if len(output.encode('utf-8'))>MAX_BYTES:raise ValueError('展开后的文件超过 128 MiB。')
    return output
