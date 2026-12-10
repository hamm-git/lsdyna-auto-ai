"""One instruction -> validated parameters. No model-generated code execution."""
from copy import deepcopy
import json
import socket
from urllib.error import HTTPError,URLError
from urllib.parse import quote
from urllib.request import Request,urlopen

from tools import compression_workbench as solver


def object_schema(properties):
    return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}


MATERIAL=object_schema({key:{'type':'number'} for key in ('density','young','poisson')})
MODEL=object_schema({**{key:{'type':'number'} for key in ('width','depth','lowerHeight','upperHeight','duration','compression','force')},
                     'divisions':{'type':'integer'},'loadMode':{'type':'string','enum':['displacement','force']}})
BASE=object_schema({'materials':{'type':'array','items':MATERIAL},'model':MODEL,
                   'contact':object_schema({'slave':{'type':'integer'},'master':{'type':'integer'},'static':{'type':'number'},'dynamic':{'type':'number'}})})
OPERATION={'type':'string','enum':['generate','solve']}
SCHEMA=object_schema({'supported':{'type':'boolean'},'note':{'type':'string'},'label':{'type':'string'},
                      'operation':OPERATION,'base':BASE,'youngValues':{'type':'array','items':{'type':'number'}}})


def configuration():
    from tools.gpt_settings import configuration as local_configuration
    return local_configuration()


def parser_name():
    from tools.gpt_settings import selected_provider
    return 'codex_chatgpt' if selected_provider()=='codex' else 'openai_api'


def request_json(instructions,context,schema,name):
    from tools.gpt_settings import selected_provider,selected_model,credentials
    if selected_provider()=='codex':
        from tools.codex_bridge import translate
        return translate(instructions,context,schema,selected_model())
    key,model=credentials()
    if not key or not model:raise ValueError('请在连接设置中选择本机 Codex 登录，或填写 API 凭据。')
    body={'model':model,'instructions':instructions,'input':json.dumps(context,ensure_ascii=False),
          'text':{'format':{'type':'json_schema','name':name,'schema':schema,'strict':True}},'max_output_tokens':3000,'store':False}
    request=Request('https://api.openai.com/v1/responses',data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    try:
        with urlopen(request,timeout=45) as response:out=json.load(response)
    except HTTPError as exc:raise ValueError(f'GPT API 返回 HTTP {exc.code}，请核对模型、凭据和账户状态。') from None
    except (URLError,socket.timeout,TimeoutError):raise ValueError('GPT API 连接失败或超时。') from None
    texts=[c['text'] for item in out.get('output',[]) if item.get('type')=='message' for c in item.get('content',[]) if c.get('type')=='output_text']
    if out.get('status')!='completed' or len(texts)!=1:raise ValueError('GPT 未完整生成参数，请调整指令。')
    try:data=json.loads(texts[0])
    except (ValueError,TypeError):raise ValueError('GPT 没有返回有效的参数 JSON。') from None
    if not isinstance(data,dict):raise ValueError('GPT 参数结构无效。')
    return data


def check_connection(args=None):
    from tools.gpt_settings import selected_provider,credentials
    if selected_provider()=='codex':
        data=request_json('将用户输入的弹性模量从 GPa 换算为 MPa，只返回参数 JSON。',
                          {'instruction':'弹性模量70 GPa'},object_schema({'young_mpa':{'type':'number'}}),'connection_probe')
        if type(data.get('young_mpa')) not in (int,float) or data['young_mpa']!=70000:
            raise ValueError('GPT 连接测试未返回预期参数，尚未确认解析可用。')
        return {'ok':True,'testedModelResponse':True,'message':'真实 GPT 参数解析已通过：70 GPa → 70000 MPa。未生成模型或提交求解。'}
    key,model=credentials()
    if not key or not model:raise ValueError('请先保存 API 连接设置。')
    request=Request('https://api.openai.com/v1/models/'+quote(model,safe=''),headers={'Authorization':'Bearer '+key})
    try:
        with urlopen(request,timeout=15) as response:out=json.load(response)
    except HTTPError as exc:raise ValueError(f'OpenAI 连接返回 HTTP {exc.code}。') from None
    except (URLError,socket.timeout,TimeoutError):raise ValueError('OpenAI 连接失败或超时。') from None
    if out.get('id')!=model:raise ValueError('没有确认所选模型。')
    return {'ok':True,'model':model,'message':'账户与模型访问已确认；生成接口在执行指令时验证。'}


def interpret(args):
    from tools.compression_model import DEFAULT
    text=args.get('instruction','')
    if not isinstance(text,str) or not 1<=len(text.strip())<=2000:raise ValueError('指令应为 1–2000 个字符。')
    base=deepcopy(args['base']);base.setdefault('model',deepcopy(DEFAULT));solver.render(base)
    prompt=('你是一次性工程指令解析器，只将用户一句话变成当前模板参数。模板为上下两个矩形试块、线弹性材料、独立接触，'
            '下端固定，上端横向约束，Z 向位移或向下总力加载。单位 mm,N,s,t,MPa。'
            'model 字段：width/depth/lowerHeight/upperHeight 为 mm；divisions 为每边网格数1–8整数；duration 为 s；'
            'loadMode 为 displacement 或 force；compression 为 mm；force 为 N。材料 density 为 t/mm3、young 为 MPa、poisson 为泊松比。'
            'GPa乘1000，kg/m3乘1e-12。youngValues 是上块弹性模量列表，单组只返回一个值。'
            '未指定字段沿用当前默认草稿；不得编造牌号参数。超出模板的几何、材料本构、加载方向等请求 supported=false 并说明。'
            '用户要求仿真、计算、跑一下时 operation=solve；只生成/修改模型或K文件时 operation=generate；意图不清默认generate。'
            '不调用工具或执行命令。只输出 JSON。')
    data=request_json(prompt,{'instruction':text,'base':base},SCHEMA,'compression_instruction')
    if data.get('supported') is not True:raise ValueError(str(data.get('note','指令超出当前模板范围。')))
    operation=data.get('operation','generate')
    if operation not in ('generate','solve'):raise ValueError('GPT 返回的执行类型不受支持。')
    from tools import batch_tasks as batch
    payload={k:args[k] for k in ('profile','ncpu','memory','licenseServer') if k in args}
    payload.update(base=data['base'],youngValues=data['youngValues'],label=data['label'],instruction=text,parser=parser_name())
    preview=batch.plan(payload)
    return {'payload':payload,'preview':preview,'operation':operation,'note':str(data.get('note',''))}


def interpret_deck(args):
    units=args.get('units')
    if units not in ('mm-N-s-t','m-kg-s'):raise ValueError('请先选择并确认原文件单位体系。')
    from tools.keyword_deck import inspect,edit
    text=args.get('instruction','')
    if not isinstance(text,str) or not 1<=len(text.strip())<=2000:raise ValueError('请填写 1–2000 字修改指令。')
    report=inspect(args['text'],False)
    editable={c['block']:c for c in report['materials']+report['contacts']+report['velocities']+report['boundaries']+report['controls'] if c['editable']}
    entry=object_schema({'block':{'type':'integer'},'scope':{'type':'string','enum':['material','part','contact','velocity','boundary','control']},
                         'partIds':{'type':'array','items':{'type':'integer'}},
                         **{k:{'type':['number','null']} for k in ('density','young','poisson','shear','static','dynamic','scale','vx','vy','vz','fix_x','fix_y','fix_z','endtime')}})
    fields={'supported':{'type':'boolean'},'note':{'type':'string'},'edits':{'type':'array','items':entry}}
    if args.get('withOperation'):fields['operation']={'type':'string','enum':['generate','solve']}
    schema=object_schema(fields)
    prompt=('将指令转换为所列卡片的字段修改；仅修改已有 block 与 editableFields 所列可编辑字段，接触仅支持static和dynamic。'
            'JC 卡片仅支持density和shear，不能将用户修改E的意图替换成修改G，也不能改动EOS。'
            '未指定字段返回null；不编造材料牌号参数。根据部件名称和材料编号对应关系定位；名称不足以明确对应时 supported=false，要求用户给出材料编号或卡片序号，不猜测。'
            '用户按材料编号修改时scope=material、partIds=[]；按部件名称或编号修改时scope=part、partIds列出明确要求修改的部件。'
            '多个部件共享材料时不能只改其中一个部件；需要新建材料的请求不受支持。接触修改scope=contact、partIds=[]。'
            '初始速度卡支持scope=velocity、partIds=[卡片partId]、scale=倍率。翻倍/变为两倍为2；口语“提高两倍”按变为原来的2倍处理并在note说明，明确增加原值的两倍或增加200%时为3。'
            'INITIAL_VELOCITY_GENERATION 只能按倍数缩放已有平动向量。INITIAL_VELOCITY_RIGID_BODY 可按已明确部件ID和全局方向指定 vx/vy/vz 绝对值，未指定分量为null；保留旋转速度和坐标系，不把改速度变成改速度倍率。'
            '已有 BOUNDARY_SPC_SET 支持 scope=boundary，按节点集合编号 id 明确定位，fix_x/fix_y/fix_z 为0释放、1固定；方向以卡片 coordinateSystem 为准。不得通过部件名猜测节点集合，用户只说固定靶板而未明确集合编号时返回 supported=false。'
            '已有 CONTROL_TERMINATION 支持 scope=control，endtime为秒，只改ENDTIM；必须在note提醒核对加载曲线、输出及其他终止条件。'
            '材料或部件编号不存在时，明确列出现有编号；不能以部件编号冒充材料编号。'
            '其它几何、本构、新卡片请求 supported=false 并说明。只返回JSON。')
    prompt+=(' 模型采用 mm,N,s,t,MPa：GPa乘1000、kg/m³乘1e-12、m/s乘1000得到mm/s。' if units=='mm-N-s-t'
             else ' 模型采用 m,kg,s,N,Pa：GPa乘1e9、MPa乘1e6、kg/m³和m/s直接使用。')
    if args.get('withOperation'):
        prompt+='用户明确要求仿真、计算或运行时 operation=solve；只修改或生成时 operation=generate；不明确默认generate。仅运行现有模型可返回空edits。'
    data=request_json(prompt,{'instruction':text,'cards':list(editable.values()),'parts':report['parts']},schema,'keyword_edits')
    if data.get('supported') is not True:raise ValueError(str(data.get('note','当前修改超出范围。')))
    operation=data.get('operation','generate')
    if args.get('withOperation') and operation not in ('generate','solve'):raise ValueError('GPT 返回的执行意图无效。')
    edits=[]
    for entry in data.get('edits',[]):
        if not isinstance(entry,dict):raise ValueError('GPT 卡片修改结构无效。')
        card=editable.get(entry.get('block'))
        if card is None:raise ValueError('GPT 指定了未授权的卡片。')
        velocity=card['key'] in ('*INITIAL_VELOCITY_GENERATION','*INITIAL_VELOCITY_RIGID_BODY')
        boundary=card['key']=='*BOUNDARY_SPC_SET';control=card['key']=='*CONTROL_TERMINATION'
        scope=entry.get('scope','velocity' if velocity else 'boundary' if boundary else 'control' if control else 'material' if card['key'].startswith('*MAT') else 'contact')
        if scope not in ('material','part','contact','velocity','boundary','control'):raise ValueError('GPT 返回的修改对象类型无效。')
        if boundary or control:
            if scope!=('boundary' if boundary else 'control') or entry.get('partIds',[])!=[]:raise ValueError('边界或终止控制卡的修改对象不一致。')
            changes={k:v for k,v in entry.items() if k not in ('block','scope','partIds') and v is not None}
            if not changes or any(k not in card['editableFields'] for k in changes):raise ValueError('边界或终止控制字段不受支持。')
            edits.append({**card,**changes})
            continue
        if velocity:
            if scope!='velocity' or entry.get('partIds',[card['partId']])!=[card['partId']]:raise ValueError('初始速度修改必须对应所选卡片的明确部件编号。')
        elif scope=='velocity':raise ValueError('速度修改对象与卡片类型不一致。')
        if scope=='part':
            requested=entry.get('partIds')
            if not isinstance(requested,list) or not requested or any(type(i) is not int for i in requested):raise ValueError('部件修改缺少明确的部件编号。')
            references={p['id'] for p in report['parts'] if p['material']==card.get('id')}
            if not card['key'].startswith('*MAT') or set(requested)!=references:
                raise ValueError('所选部件与其它部件共享材料，或部件编号不对应；不能通过修改同一材料卡只改变其中一部分。')
        elif not velocity and (scope=='material')!=card['key'].startswith('*MAT'):raise ValueError('修改对象与卡片类型不一致。')
        changes={k:v for k,v in entry.items() if k not in ('block','scope','partIds') and v is not None}
        allowed=card.get('editableFields',('density','young','poisson')) if card['key'].startswith('*MAT') or velocity else ('static','dynamic')
        if any(k not in allowed for k in changes):raise ValueError('GPT 指定了不支持的字段。')
        edits.append({**card,**changes})
    if not edits and not args.get('withOperation'):raise ValueError('指令没有产生可应用的参数修改。')
    result=edit(args['text'],edits,args.get('withMesh',True))
    note=str(data.get('note',''))
    if any(item['kind']=='control' for item in result['plan']['changes']):
        note=(note+' 已修改终止时间，请核对加载曲线、输出频率和其他终止条件。').strip()
    if any(item['kind']=='boundary' for item in result['plan']['changes']):
        note=(note+' 修改约束可能改变整体运动，请确认节点集合和坐标系。').strip()
    return {**result,'note':note,'parser':parser_name(),'operation':operation}
