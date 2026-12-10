"""One independent instruction, one validated model snapshot, optional solve."""
from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import uuid

ROOT=Path(__file__).resolve().parents[1]/'runs/instructions'
LOCK=threading.RLock()
ACTIVE=set()


def _stamp():return datetime.now(timezone.utc).isoformat()


def _save(record):
    from tools.batch_tasks import atomic
    ROOT.mkdir(parents=True,exist_ok=True)
    atomic(ROOT/(record['id']+'.json'),record)


def _read(identifier):
    if not isinstance(identifier,str) or not re.fullmatch(r'command-[a-f0-9]{12}',identifier):raise ValueError('指令编号无效。')
    try:return json.loads((ROOT/(identifier+'.json')).read_text('utf-8'))
    except FileNotFoundError:raise ValueError('未找到该次指令记录。') from None


def inspect(identifier):
    with LOCK:return deepcopy(_read(identifier))


def task_plan(task_id, sha):
    if not isinstance(task_id,str) or not re.fullmatch(r'batch-[a-f0-9]{12}',task_id):raise ValueError('任务编号无效。')
    try:plan=json.loads((ROOT/'plans'/(task_id+'.json')).read_text('utf-8'))
    except (OSError,ValueError):return None
    if not isinstance(plan,dict) or plan.get('version')!=1 or plan.get('outputSha256')!=sha or not isinstance(plan.get('changes'),list):return None
    return plan


def _imported_context(args):
    """Use the selected archived deck; never substitute the default template."""
    from tools import batch_tasks,compression_workbench as solver
    target=args['target']
    if not isinstance(target,dict) or set(target)!={'taskId','caseId','sha256'}:raise ValueError('请选择明确的模型与工况版本。')
    path=batch_tasks.folder(target['taskId']);task=batch_tasks.read(path.name)
    if task.get('template')!='imported_keyword_v1':raise ValueError('所选任务不是导入模型。')
    unit_maps={'mm-N-s-t':{'length':'mm','force':'N','time':'s','mass':'t','stress':'MPa'},
               'm-kg-s':{'length':'m','force':'N','time':'s','mass':'kg','stress':'Pa'}}
    unit_system=next((key for key,value in unit_maps.items() if task.get('units')==value),None)
    if unit_system is None:raise ValueError('所选模型单位未明确确认，不能执行指令。')
    case_id=target['caseId']
    if not isinstance(case_id,str) or not re.fullmatch(r'case-[0-9]{4}',case_id):raise ValueError('工况编号无效。')
    case=next((c for c in task['cases'] if c['id']==case_id),None)
    if case is None:raise ValueError('未找到所选工况。')
    raw=(path/case_id/'compression.k').read_bytes()
    if target['sha256']!=case['sha256'] or solver.digest(raw)!=case['sha256']:
        raise ValueError('模型版本已变化或归档输入不一致，请重新读取后执行。')
    return {'text':raw.decode('utf-8'),'units':unit_system,'settings':deepcopy(task['settings']),
            'post':deepcopy(case.get('post',task.get('post',{}))),'label':task['label'],
            'target':deepcopy(target)}


def _interpret_imported(args):
    from tools import task_intent
    source=args['_source']
    parsed=task_intent.interpret_deck({'text':source['text'],'instruction':args['instruction'],'units':source['units'],'withOperation':True,'withMesh':False})
    payload={**source['settings'],'label':(source['label']+'（指令版本）')[:120],
             'deckText':parsed['text'],'originalText':source['text'],'units':source['units'],
             'post':source['post'],'instruction':args['instruction'],'parser':parsed['parser'],
             'derivedFrom':source['target']}
    return {'payload':payload,'note':parsed['note'],'operation':parsed['operation'],'plan':parsed['plan']}


def start(args):
    text=args.get('instruction','')
    if not isinstance(text,str) or not 1<=len(text.strip())<=2000:raise ValueError('请输入 1–2000 字的工程指令。')
    request_id=args.get('requestId')
    if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,80}',request_id):raise ValueError('请求标识无效，请刷新页面。')
    if '_source' in args:raise ValueError('请求不能携带内部模型上下文。')
    prepared=deepcopy(args)
    if 'target' in args:prepared['_source']=_imported_context(args)
    else:
        from tools import compression_workbench as solver
        solver.render(args['base'])
    fingerprint=hashlib.sha256(json.dumps(args,sort_keys=True,allow_nan=False).encode()).hexdigest()
    with LOCK:
        ROOT.mkdir(parents=True,exist_ok=True)
        for path in ROOT.glob('command-*.json'):
            try:record=json.loads(path.read_text('utf-8'))
            except (OSError,ValueError):continue
            if not isinstance(record,dict):continue
            if record.get('requestId')==request_id:
                if record['fingerprint']!=fingerprint:raise ValueError('同一请求标识不能用于不同指令。')
                return record
        if ACTIVE:raise ValueError('上一条指令仍在解析，请等待完成。')
        record={'id':'command-'+uuid.uuid4().hex[:12],'requestId':request_id,'fingerprint':fingerprint,
                'instruction':text,'status':'parsing','message':'GPT 正在解析指令…','task_id':'','created':_stamp(),'updated':_stamp()}
        if 'target' in args:record['target']=deepcopy(args['target'])
        _save(record);ACTIVE.add(record['id'])
    threading.Thread(target=_execute,args=(record['id'],prepared),daemon=True).start()
    return record


def _update(identifier,**changes):
    with LOCK:
        record=_read(identifier);record.update(changes,updated=_stamp());_save(record)


def _execute(identifier,args):
    try:
        from tools import task_intent,batch_tasks
        parsed=_interpret_imported(args) if '_source' in args else task_intent.interpret(args)
        _update(identifier,status='generating',message='参数已校验，正在生成模型和 K 文件…',note=parsed['note'])
        task=batch_tasks.create(parsed['payload'])
        _update(identifier,task_id=task['id'])
        if parsed.get('plan'):
            plan=parsed['plan']
            if len(task['cases'])!=1 or plan['outputSha256']!=task['cases'][0]['sha256']:raise ValueError('修改记录与生成的 K 文件不一致。')
            destination=ROOT/'plans';destination.mkdir(parents=True,exist_ok=True)
            batch_tasks.atomic(destination/(task['id']+'.json'),plan)
            _update(identifier,keywordPlan=plan)
        solve=args.get('autoRun') is True and parsed['operation']=='solve'
        if solve:
            _update(identifier,status='submitting',message='模型已生成，正在提交 LS-DYNA…')
            batch_tasks.queue({'id':task['id'],'mode':'resume'})
            _update(identifier,status='submitted',message='已提交计算，正在读取实际运行状态。')
        else:_update(identifier,status='generated',message='模型与 K 文件已生成，可直接查看或开始计算。')
    except Exception as exc:
        _update(identifier,status='error',message=str(exc))
    finally:
        with LOCK:ACTIVE.discard(identifier)
