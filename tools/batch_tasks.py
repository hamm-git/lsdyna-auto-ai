"""Persistent LS-DYNA batch tasks driven directly by Python."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import msvcrt
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from tools import compression_workbench as solver

ROOT=solver.ROOT
BATCHES=ROOT/"runs"/"batches"
ENGINE_THREAD_LOCK=threading.Lock()
FILES={"compression.k","manifest.json","summary.csv","task.json","console.log","launch.cmd","launch.json",
       "curves.json","force-displacement.csv","license-check.json","parameters.json","report.html","original.k","changes.diff",
       "solver-quality.json","initialization-quality.json","l0.json","l0.log","l0-adjudication.json"}
SKILL_SCRIPTS=Path(os.environ.get('LSDYNA_CHECKER_SCRIPTS',str(ROOT/'tools/checker')))


def stamp():
    return datetime.now(timezone.utc).isoformat()


def atomic(path,data):
    raw=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False).encode("utf8")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    # Windows readers or antivirus can briefly hold a sharing lock while the
    # UI polls.  Retry the atomic replace, never rewrite the live JSON in place.
    for attempt in range(50):
        try:
            Path(stream.name).replace(path)
            break
        except PermissionError:
            if attempt==49:raise
            time.sleep(.1)


def folder(task):
    if not isinstance(task,str) or not re.fullmatch(r"batch-[0-9a-f]{12}",task):
        raise ValueError("任务编号无效")
    path=BATCHES/task
    if not (path/"manifest.json").is_file():
        raise ValueError("任务不存在")
    return path


@contextmanager
def engine_lock():
    if not ENGINE_THREAD_LOCK.acquire(blocking=False):
        raise ValueError("批处理引擎正在执行其他任务")
    try:
        BATCHES.mkdir(parents=True,exist_ok=True)
        with (BATCHES/"engine.lock").open("a+b") as stream:
            if stream.seek(0,2)==0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                raise ValueError("批处理引擎正在执行其他任务") from exc
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
    finally:
        ENGINE_THREAD_LOCK.release()


def plan_imported(args):
    from tools.keyword_deck import inspect, edit, MAX_BYTES
    text=args['deckText']
    original=args.get('originalText',text)
    if not isinstance(original,str) or len(original.encode('utf-8'))>MAX_BYTES:raise ValueError('原始文件大小无效。')
    report=inspect(text,False)
    if not report['ok']:raise ValueError('模型结构检查失败：'+'；'.join(report['errors'][:5]))
    profile=args.get('profile','msmpi');executable=solver.solver_path(profile)
    ncpu=args.get('ncpu',1);memory=args.get('memory','20m')
    elements=report['counts']['solids']+report['counts']['shells']
    if type(ncpu) is not int or not 1<=ncpu<=max(os.cpu_count() or 1,1):raise ValueError('计算进程数超出本机范围。')
    if profile=='msmpi' and ncpu>elements:raise ValueError(f'MPI 进程数 {ncpu} 超过模型的 {elements} 个单元。')
    if not isinstance(memory,str) or not re.fullmatch(r'[1-9][0-9]{0,7}[mkMK]?',memory):raise ValueError('内存参数无效。')
    units=args.get('units')
    unit_maps={'mm-N-s-t':{'length':'mm','force':'N','time':'s','mass':'t','stress':'MPa'},
               'm-kg-s':{'length':'m','force':'N','time':'s','mass':'kg','stress':'Pa'}}
    if units not in unit_maps:raise ValueError('请明确选择并确认模型单位体系。')
    post=args.get('post',{})
    node=post.get('node');contact=post.get('contact',1);axis=post.get('axis','z')
    if node is not None and (type(node) is not int or node<=0):raise ValueError('监测节点必须是正整数或留空。')
    if contact is not None and (type(contact) is not int or contact<=0):raise ValueError('接触编号必须是正整数或留空。')
    if axis not in ('x','y','z'):raise ValueError('位移方向无效。')
    values=args.get('scanValues',[])
    if not isinstance(values,list) or len(values)>20:raise ValueError('导入模型每次最多扫描 20 个参数值。')
    scan=next((m for m in report['materials'] if m['editable'] and 'young' in m.get('editableFields',('young',)) and m['block']==args.get('scanBlock')),None)
    if values and scan is None:raise ValueError('请选择可编辑材料作为扫描对象。')
    if max(len(values),1)*len(text.encode('utf-8'))>2*MAX_BYTES:raise ValueError('本批次模型快照总量超过 256 MiB，请减小批次数量。')
    cases=[]
    for i,value in enumerate(values or [None],1):
        source=text
        if value is not None:
            value=solver.number(value,.001,1e15 if units=='m-kg-s' else 1e10)
            source=edit(text,[{**scan,'young':value}])['text']
        cases.append({'id':f'case-{i:04d}','parameters':{'kind':'imported','counts':{**report['counts'],'elements':elements},'scan_young':value},
                      'sha256':solver.digest(source.encode('utf-8')),'phase':'待计算','attempt':0,'deck_text':source})
    label=args.get('label','导入模型分析')
    if not isinstance(label,str) or not 1<=len(label.strip())<=120:raise ValueError('分析名称应为 1–120 个字符。')
    result={'label':label.strip(),'instruction':str(args.get('instruction',''))[:2000],'parser':args.get('parser','manual'),
            'template':'imported_keyword_v1','cases':cases,'post':{'node':node,'contact':contact,'axis':axis,'target':None,'template':'imported','quasistatic':False,'unitSystem':units},
            'settings':{'profile':profile,'ncpu':ncpu,'memory':memory,'licenseServer':solver.validate_address(args.get('licenseServer',solver.license_address())),'solver':str(executable)},
            'units':unit_maps[units],'checks':report}
    if 'derivedFrom' in args:
        parent=args['derivedFrom']
        if not isinstance(parent,dict) or set(parent)!={'taskId','caseId','sha256'}:raise ValueError('来源模型引用无效。')
        previous=read(parent['taskId'])
        case=next((c for c in previous['cases'] if c['id']==parent['caseId']),None)
        if case is None or case['sha256']!=parent['sha256'] or solver.digest(original.encode('utf-8'))!=parent['sha256']:
            raise ValueError('来源模型与修改前输入不一致。')
        result['derivedFrom']=deepcopy(parent)
    return result


def preview(args):
    task=plan(args)
    for case in task['cases']:case.pop('deck_text',None)
    return task


def plan(args):
    if "deckText" in args:
        return plan_imported(args)
    base=deepcopy(args["base"])
    solver.render(base)
    values=args["youngValues"]
    if not isinstance(values,list) or not 1<=len(values)<=100:
        raise ValueError("每批支持 1–100 个弹性模量")
    profile=args.get("profile","msmpi")
    executable=solver.solver_path(profile)
    ncpu=args.get("ncpu",1)
    memory=args.get("memory","20m")
    if type(ncpu) is not int or not 1<=ncpu<=max(os.cpu_count() or 1,1):
        raise ValueError("CPU 数量超出本机范围")
    limit=2*base.get('model',{}).get('divisions',1)**3
    if profile=="msmpi" and ncpu>limit:
        raise ValueError(f"当前压缩模板有 {limit} 个单元，MPI 进程数不能超过单元数；建议使用 1 个进程。")
    if not isinstance(memory,str) or not re.fullmatch(r"[1-9][0-9]{0,7}[mkMK]?",memory):
        raise ValueError("内存参数格式无效")
    address=solver.validate_address(args.get("licenseServer",solver.license_address()))
    cases=[]
    for i,value in enumerate(values,1):
        E=solver.number(value,.001,1e7)
        data=deepcopy(base)
        data["materials"][1]["young"]=E
        raw=solver.render(data)
        if solver.render(solver.parse(raw))!=raw:
            raise ValueError("K 文件回读不一致")
        cases.append({"id":f"case-{i:04d}","parameters":data,"sha256":solver.digest(raw),"phase":"待计算","attempt":0})
    instruction=args.get("instruction","")
    if not isinstance(instruction,str) or len(instruction)>2000:raise ValueError("任务指令长度无效")
    label=args.get("label","双试块压缩参数批次")
    if not isinstance(label,str) or not 1<=len(label.strip())<=120:
        raise ValueError("任务名称应为 1–120 个字符")
    result={"label":label.strip(),"instruction":instruction,"parser":args.get("parser","manual"),"template":"compression_parametric_v2" if 'model' in base else "two_block_compression_v1","cases":cases,
            "settings":{"profile":profile,"ncpu":ncpu,"memory":memory,"licenseServer":address,"solver":str(executable)},
            "units":{"length":"mm","force":"N","time":"s","mass":"t","stress":"MPa"}}
    if 'model' in base:
        from tools.compression_model import post
        result['post']=post(base['model'])
    return result


def create(args):
    task=plan(args)
    BATCHES.mkdir(parents=True,exist_ok=True)
    path=BATCHES/("batch-"+uuid.uuid4().hex[:12])
    path.mkdir()
    for case in task["cases"]:
        dest=path/case["id"]
        dest.mkdir()
        raw=case.pop("deck_text",None)
        (dest/"compression.k").write_bytes(raw.encode('utf-8') if raw is not None else solver.render(case["parameters"]))
        if raw is not None:
            original=args.get('originalText',args['deckText'])
            from tools.keyword_deck import MAX_BYTES
            if not isinstance(original,str) or len(original.encode('utf-8'))>MAX_BYTES:raise ValueError('原始文件大小无效')
            (dest/'original.k').write_text(original,encoding='utf-8',newline='')
            write_deck_diff(original,raw,dest/'changes.diff')
        atomic(dest/"parameters.json",case["parameters"])
        if raw is not None:
            from tools.keyword_deck import inspect,MAX_PREVIEW_BYTES
            if len(raw.encode('utf-8'))>MAX_PREVIEW_BYTES:
                mesh={'ok':False,'nodes':[],'shells':[],'meta':{'meshVersion':2,'previewUnavailable':'模型较大，请使用 LS-PrePost 查看完整模型。'}}
            else:mesh=inspect(raw)['mesh']
            atomic(dest/'mesh.json',mesh)
    task.update(id=path.name,created=stamp(),updated=stamp(),phase="已生成")
    atomic(path/"task.json",deepcopy(task))
    persist(path,task)
    select_task({"id":path.name})
    return task


def write_deck_diff(original,updated,destination):
    """Avoid difflib's multi-gigabyte line index on large decks."""
    from tools.keyword_deck import MAX_PREVIEW_BYTES
    if len(original.encode('utf-8'))<=MAX_PREVIEW_BYTES:
        import difflib
        destination.write_text(''.join(difflib.unified_diff(original.splitlines(True),updated.splitlines(True),fromfile='original.k',tofile='compression.k')),encoding='utf-8',newline='')
        return
    import itertools
    def iter_lines(text):
        start=0
        while start<len(text):
            end=text.find('\n',start)
            if end<0:yield text[start:];return
            yield text[start:end+1];start=end+1
    with destination.open('w',encoding='utf-8',newline='') as out:
        out.write('--- original.k\n+++ compression.k\n');changed=0
        for n,(a,b) in enumerate(itertools.zip_longest(iter_lines(original),iter_lines(updated)),1):
            if a is None or b is None:raise ValueError('大模型自动修改不能增删行；请在外部编辑器完成结构调整。')
            if a!=b:
                changed+=1
                if changed>10000:raise ValueError('大模型变更行数超过安全上限。')
                out.write(f'@@ -{n},1 +{n},1 @@\n-'+a.rstrip('\r\n')+'\n+'+b.rstrip('\r\n')+'\n')


def persist(path,task):
    task["updated"]=stamp()
    atomic(path/"manifest.json",task)
    with tempfile.NamedTemporaryFile("w",dir=path,newline="",encoding="utf-8-sig",delete=False) as stream:
        writer=csv.writer(stream)
        writer.writerow(["case","upper_young_MPa","state","attempt","deck_sha256","run_directory","message",
                         "result_quality","final_compression_mm","peak_contact_force_N","final_kinetic_internal_ratio"])
        for case in task["cases"]:
            result=case.get("result_summary",{})
            parameters=case["parameters"]
            young=parameters.get('scan_young','') if parameters.get('kind')=='imported' else parameters['materials'][1]['young']
            writer.writerow([case["id"],young,case["phase"],case["attempt"],
                             case["sha256"],case.get("run",""),case.get("message",""),result.get("quality",""),
                             result.get("final_compression_mm",""),result.get("peak_contact_force_N",""),result.get("final_kinetic_internal_ratio","")])
    Path(stream.name).replace(path/"summary.csv")


def read(task):
    path=folder(task)
    return json.loads((path/"manifest.json").read_text("utf8"))


def inspect_task(task_id):
    task=read(task_id)
    if task["phase"]!="运行中":return task
    try:
        with engine_lock():
            task=read(task_id)
            if task["phase"]!="运行中":return task
            # Acquiring this lock proves the recorded worker no longer owns
            # the engine. Its child might survive, so never auto-retry it.
            for case in task["cases"]:
                if case["phase"]=="运行中":
                    case.update(phase="状态未知",message="批处理进程已中断，原求解进程及结果需要核对")
            task["phase"]="需核对中断任务"
            persist(folder(task_id),task)
    except ValueError:
        return task
    return task


def update_case(args):
    with engine_lock():
        path=folder(args["id"])
        task=read(path.name)
        if task.get('template')=='imported_keyword_v1':raise ValueError('导入模型请在关键字编辑器中修改，并保存为新的分析任务。')
        case=next((c for c in task["cases"] if c["id"]==args["case"]),None)
        if case is None:raise ValueError("工况不存在")
        if case["attempt"] or case["phase"]!="待计算":
            raise ValueError("此工况已有提交记录，请创建新批次以保留原始参数与结果")
        if args.get("sha256")!=case["sha256"]:raise ValueError("工况版本已变化，请重新读取")
        raw=solver.render(args["parameters"])
        parsed=solver.parse(raw)
        if solver.render(parsed)!=raw:raise ValueError("修改后 K 文件回读不一致")
        previous=case["sha256"]
        destination=path/case["id"]
        with tempfile.NamedTemporaryFile(dir=destination,delete=False) as stream:stream.write(raw)
        Path(stream.name).replace(destination/"compression.k")
        atomic(destination/"parameters.json",parsed)
        case.update(parameters=parsed,sha256=solver.digest(raw))
        if 'model' in parsed:
            from tools.compression_model import post
            case['post']=post(parsed['model'])
        task.setdefault("changes",[]).append({"case":case["id"],"previous":previous,"sha256":case["sha256"],"time":stamp()})
        persist(path,task)
        return case_detail(path.name,case["id"])


def list_tasks():
    BATCHES.mkdir(parents=True,exist_ok=True)
    tasks=[]
    active_file=BATCHES/"active.json"
    active=json.loads(active_file.read_text("utf8"))["id"] if active_file.is_file() else ""
    for path in sorted(BATCHES.glob("batch-*/manifest.json"),key=lambda p:p.stat().st_mtime_ns,reverse=True):
        data=inspect_task(path.parent.name)
        tasks.append({**{key:data[key] for key in ("id","label","phase","updated")},"active":data["id"]==active})
    return tasks


def select_task(args):
    path=folder(args["id"])
    atomic(BATCHES/"active.json",{"id":path.name})
    return {"id":path.name}


def queue(args):
    path=folder(args["id"])
    mode=args.get("mode","resume")
    if mode not in ("resume","retry"):raise ValueError("未知续算模式")
    with engine_lock():
        task=read(path.name)
        limit=min(c['parameters'].get('counts',{}).get('elements',2*c['parameters'].get('model',{}).get('divisions',1)**3) for c in task['cases'])
        if task["settings"]["profile"]=="msmpi" and task["settings"]["ncpu"]>limit:
            raise ValueError(f"此任务的 MPI 进程数超过模型的 {limit} 个单元。请修改运行设置，重新生成模型。")
        if any(c["phase"] in ("运行中","状态未知") for c in task["cases"]):
            # A worker holding the engine lock cannot reach this branch. Never
            # rerun an orphaned solver because its PID may have been reused.
            for case in task["cases"]:
                if case["phase"]=="运行中":case["phase"]="状态未知"
            task["phase"]="需核对中断任务"
            persist(path,task)
            raise ValueError("检测到中断的运行记录，请核对原进程和结果后处理")
        if not any(c["phase"]=="待计算" or mode=="retry" and c["phase"] in ("失败","已停止") for c in task["cases"]):
            raise ValueError("没有可运行的工况")
        if (path/"stop.request").exists():(path/"stop.request").unlink()
        task["worker_pid"]=None
        persist(path,task)
        worker=Path(sys.executable)
        with (path/"worker.log").open("ab") as log:
            proc=subprocess.Popen([str(worker),"-m","tools.batch_tasks","run",path.name,mode],cwd=ROOT,
                                  stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    # A first launch in a freshly installed environment can take longer while Python imports dependencies.
    for _ in range(600):
        accepted_pid=read(path.name).get("worker_pid")
        if accepted_pid:
            return {"id":path.name,"message":"批处理引擎已接收任务","worker_pid":accepted_pid}
        if proc.poll() is not None:raise ValueError("批处理引擎未接收任务，请查看任务目录的 worker.log")
        time.sleep(.05)
    raise ValueError("引擎仍在初始化，请刷新任务状态后再操作")


def stop(args):
    path=folder(args["id"])
    (path/"stop.request").write_text(stamp(),encoding="ascii")
    return {"message":"已请求停止；待当前进程树退出后更新状态"}


def log_tail(path):
    pieces=[]
    for name in ("l0.log","initialization/console.log","console.log","d3hsp","messag","mes0000"):
        source=path/name
        if source.is_file():
            with source.open("rb") as stream:
                stream.seek(max(0,source.stat().st_size-20000))
                pieces.append(stream.read().decode(errors="replace"))
    return "\n".join(pieces)


def classify(path,code):
    log=log_tail(path)
    flat="".join(log.lower().split())
    if "[license/error]" in log.lower() or "error70022" in flat:return "失败","许可签出失败"
    if "invalid hostid in collect result" in log.lower():return "失败","MPI 启动失败"
    if "error20019" in flat:return "失败","MPI 进程数超过单元数"
    if "errortermination" in flat or code!=0:return "失败","求解异常终止"
    outputs=[*path.glob('d3plot*'),*path.glob('binout*'),*[path/name for name in ('glstat','nodout','rcforc')]]
    required=any(file.is_file() and file.stat().st_size>0 for file in outputs)
    if "normaltermination" in flat and required:return "完成",""
    return "失败","缺少正常终止标记或结果文件"


def extract(path,settings=None):
    from tools.compression_results import extract as extract_outputs
    curves=extract_outputs(path,settings)
    if not curves["force_displacement"]:
        return "能量结果已提取；未配置或缺少节点/接触力曲线。" if curves['energy'].get('time') else "计算完成；位移或接触力输出不足，曲线不可用"
    return "曲线已提取；结果需要复核" if curves["quality"]["status"]=="review_required" else "曲线已提取；尚待工程验证"


def result_summary(run):
    data=json.loads((run/"curves.json").read_text("utf8"))
    return {**data.get("metrics",{}),"quality":data.get("quality",{}).get("status","not_validated")}


def reextract(args):
    """Rebuild derived files for completed runs; never submit another solve."""
    path=folder(args["id"])
    with engine_lock():
        task=read(path.name)
        selected=args.get("case")
        cases=[c for c in task["cases"] if selected is None or c["id"]==selected]
        if not cases:raise ValueError("未找到指定方案")
        eligible=[c for c in cases if c["phase"]=="完成" and c.get("run")]
        if not eligible:raise ValueError("没有已正常完成、可以重新读取结果的方案")
        for case in eligible:
            run=path/case["run"]
            if classify(run,0)[0]!="完成":raise ValueError("原始输出不满足正常终止条件，不能作为已完成结果提取")
            case["message"]=extract(run,case.get('post',task.get('post')))
            case["result_summary"]=result_summary(run)
        persist(path,task)
        return {"id":path.name,"message":"已重新读取真实结果，未重新提交计算。","count":len(eligible)}


def terminate_owned(proc):
    """Stop only this worker's live child and report whether the tree was stopped."""
    if proc.poll() is not None:return True
    killed=subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],capture_output=True,timeout=10,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    confirmed=killed.returncode==0
    if proc.poll() is None and not confirmed:proc.terminate()
    proc.wait(timeout=10)
    return confirmed


def imported_trial_input(raw):
    """Make a separate 50-cycle trial without changing the production deck."""
    from tools import keyword_deck
    matches=list(re.finditer(rb'(?im)^[ \t]*\*CONTROL_TERMINATION[ \t]*(?:\r?\n|$)',raw))
    if len(matches)!=1:
        raise ValueError('初始化试算需要唯一的普通 *CONTROL_TERMINATION 卡；请先检查模型。')
    start=matches[0].end()
    while start<len(raw):
        end=raw.find(b'\n',start);end=len(raw) if end<0 else end+1
        line=raw[start:end]
        if line.strip() and not line.lstrip().startswith(b'$'):break
        start=end
    else:raise ValueError('初始化试算的终止卡缺少数据。')
    if line.lstrip().startswith(b'*'):raise ValueError('初始化试算的终止卡缺少数据。')
    try:card=line.decode('ascii')
    except UnicodeDecodeError:raise ValueError('终止卡数据含非数值字符，不能进行自动试算。') from None
    values=keyword_deck.fields(card)
    if not values or not values[0]:raise ValueError('初始化试算需要明确的终止时间 ENDTIM。')
    endtime=keyword_deck.number(values[0])
    if endtime<=0:raise ValueError('终止时间 ENDTIM 必须为正数。')
    trial_card=keyword_deck._replace_fields(card,{1:50}).encode('ascii')
    return raw[:start]+trial_card+raw[end:],endtime


def solver_quality(run, expected_endtim=None):
    import runpy
    parser=SKILL_SCRIPTS/'parse_results.py'
    if not parser.is_file():raise ValueError('缺少 LS-DYNA 质量检查器。请设置 LSDYNA_CHECKER_SCRIPTS 指向受支持的检查工具目录。')
    report=runpy.run_path(str(parser))['build_report'](str(run),.10,.10,5.0,expected_endtim)
    atomic(run/'solver-quality.json',report)
    return report


def adjudicate_l0_set_fields(report,deck,independent):
    """Recognize only verified 10-column SET solver-name false positives."""
    errors=report.get('errors',[])
    if not errors or not independent.get('ok'):return None
    if report.get('stats',{}).get('nodes')!=independent.get('counts',{}).get('nodes'):return None
    specs={}
    pattern=re.compile(r"^(SET_PART_LIST_TITLE|SET_NODE_LIST_TITLE|SET_SOLID_TITLE) \(.*:(\d+)\) data card 1: token '([^']+)' spans a 10-column field boundary")
    for error in errors:
        match=pattern.search(error)
        if not match:return None
        key,line,token=match.groups();line=int(line)
        if (key in ('SET_PART_LIST_TITLE','SET_NODE_LIST_TITLE') and token!='0.0MECH') or (key=='SET_SOLID_TITLE' and token!='1MECH'):return None
        specs[line]=(key,token)
    found={};current=None;data_count=0
    with Path(deck).open('r',encoding='utf8') as stream:
        for number,line in enumerate(stream,1):
            if number in specs:
                current=number;data_count=0
                if line.strip().upper()!='*'+specs[number][0]:return None
                continue
            if current is None:continue
            if line.lstrip().startswith('*'):return None
            if not line.strip() or line.lstrip().startswith('$'):continue
            data_count+=1
            if data_count==2:
                fields=[line[i:i+10].strip() for i in range(0,len(line.rstrip('\r\n')),10)]
                key=specs[current][0]
                if key=='SET_SOLID_TITLE':valid=len(fields)>=2 and fields[0]=='1' and fields[1]=='MECH'
                else:valid=len(fields)>=6 and fields[4]=='0.0' and fields[5]=='MECH'
                if not valid:return None
                found[current]={'keyword':key,'keywordLine':current,'cardLine':number,'fields':fields}
                current=None
                if len(found)==len(specs):break
    if len(found)!=len(specs):return None
    return {'checkerVerdict':'FAIL','status':'adjudicated_known_format_false_positives',
            'reason':'每条报错均为完整相邻的10列数值和MECH字符字段；独立网格引用检查通过。原始检查器结果仍保留为FAIL，必须继续求解器初始化和完整检查。',
            'independentCounts':independent.get('counts'),'evidence':list(found.values()),
            'reference':'LS-DYNA R14 Keyword Manual, *SET_SOLID Card 1 SID/SOLVER'}


def run_task(task_id,mode):
    with engine_lock():
        path=folder(task_id)
        task=read(task_id)
        task["worker_pid"]=os.getpid()
        task["phase"]="运行中"
        persist(path,task)
        for case in task["cases"]:
            eligible=case["phase"]=="待计算" or mode=="retry" and case["phase"] in ("失败","已停止")
            if not eligible:continue
            if (path/"stop.request").exists():break
            raw=(path/case["id"]/"compression.k").read_bytes()
            if hashlib.sha256(raw).hexdigest()!=case["sha256"]:
                case.update(phase="失败",message="K 文件已被外部修改，请重新生成任务")
                persist(path,task)
                continue
            case["attempt"]+=1
            run=path/case["id"]/f"attempt-{case['attempt']:03d}"
            run.mkdir()
            case.update(phase="运行中",run=str(run.relative_to(path)),message="")
            persist(path,task)
            proc=None
            try:
                settings=task["settings"]
                if str(solver.solver_path(settings["profile"]))!=settings["solver"]:
                    raise ValueError("求解器安装位置已变化，请重新生成任务")
                if (path/"stop.request").exists():
                    case["phase"]="已停止"
                    persist(path,task)
                    break
                expected_endtim=None
                if task.get('template')=='imported_keyword_v1':
                    trial_raw,expected_endtim=imported_trial_input(raw)
                    verifier=SKILL_SCRIPTS/'check_kfile.py'
                    if not verifier.is_file():raise ValueError('缺少 LS-DYNA 静态检查器。请设置 LSDYNA_CHECKER_SCRIPTS 指向受支持的检查工具目录。')
                    case['message']='正在执行 K 文件静态检查';persist(path,task)
                    with (run/'l0.log').open('wb') as log:
                        proc=subprocess.Popen([sys.executable,str(verifier),str(path/case['id']/'compression.k'),'--json',str(run/'l0.json')],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
                        while proc.poll() is None:
                            if (path/'stop.request').exists():
                                if not terminate_owned(proc):case.update(phase='状态未知',message='未确认静态检查进程树结束，请核对')
                                break
                            time.sleep(.3)
                    if case['phase']=='状态未知':persist(path,task);break
                    if (path/'stop.request').exists():case.update(phase='已停止',message='用户停止');persist(path,task);break
                    if not (run/'l0.json').is_file():raise ValueError('静态检查未产生报告，请查看 l0.log。')
                    l0=json.loads((run/'l0.json').read_text('utf8'));case['static_quality']=l0
                    if proc.returncode!=0 or l0.get('verdict')!='PASS':
                        adjudication=adjudicate_l0_set_fields(l0,path/case['id']/'compression.k',task.get('checks',{}))
                        if adjudication is None:raise ValueError('静态检查未通过，请查看 l0.json；检查器可能对部分合法卡片存在误报，需人工核对。')
                        atomic(run/'l0-adjudication.json',adjudication);case['static_adjudication']=adjudication
                    trial=run/'initialization';trial.mkdir()
                    case['message']='正在执行独立的 50 周期初始化试算';persist(path,task)
                    proc=solver.start_lsdyna(trial_raw,settings,trial)
                    case['solver_pid']=proc.pid;persist(path,task)
                    while proc.poll() is None:
                        if (path/'stop.request').exists():
                            if not terminate_owned(proc):case.update(phase='状态未知',message='未确认初始化进程树结束，请核对')
                            break
                        time.sleep(.3)
                    if case['phase']=='状态未知':persist(path,task);break
                    if (path/'stop.request').exists():case.update(phase='已停止',message='用户停止');persist(path,task);break
                    if proc.returncode!=0:raise ValueError('初始化试算未正常完成，请查看 initialization/console.log。')
                    l1=solver_quality(trial);case['initialization_quality']=l1
                    if l1['verdict']=='FAIL':raise ValueError('初始化试算未通过，请查看 initialization/solver-quality.json。')
                    case['message']='初始化试算完成，正在进行完整计算';persist(path,task)
                proc=solver.start_lsdyna(raw,settings,run)
                case["solver_pid"]=proc.pid
                persist(path,task)
                while proc.poll() is None:
                    if (path/"stop.request").exists():
                        if not terminate_owned(proc):
                            case.update(phase="状态未知",message="主进程已结束，未确认整个进程树已退出，请核对后续算")
                        break
                    time.sleep(.3)
                if case["phase"]=="状态未知":pass
                elif (path/"stop.request").exists():
                    case.update(phase="已停止",message="用户停止")
                else:
                    phase,message=classify(run,proc.returncode)
                    if phase=='完成' and expected_endtim is not None:
                        l2=solver_quality(run,expected_endtim);case['solver_quality']=l2
                        if l2['verdict']=='FAIL':phase,message='失败','完整求解未通过数值硬检查，请查看 solver-quality.json。'
                    case.update(phase=phase,message=message)
                    if phase=="完成":
                        try:
                            case["message"]=extract(run,case.get('post',task.get('post')))
                            if case.get('solver_quality',{}).get('verdict')=='WARN':case['message']+='；数值检查有警告或缺失数据，请复核。'
                            case["result_summary"]=result_summary(run)
                        except Exception as exc:case["message"]="求解完成，提取失败："+str(exc)
            except Exception as exc:
                # Do not release the engine and launch a second solver while
                # this owned process might still be running.
                if proc is not None and proc.poll() is None:
                    if not terminate_owned(proc):
                        case.update(phase="状态未知",message="异常退出后未能确认进程树结束："+str(exc))
                        persist(path,task)
                        break
                case.update(phase="失败",message=str(exc))
            persist(path,task)
            if case.get("message") in ("许可签出失败","MPI 启动失败"):break
        phases=[c["phase"] for c in task["cases"]]
        task["phase"]="需核对中断任务" if "状态未知" in phases else "全部完成" if all(p=="完成" for p in phases) else "已停止" if (path/"stop.request").exists() else "待处理"
        persist(path,task)


def preview_mesh(parameters=None):
    if parameters and 'model' in parameters:
        from tools.compression_model import preview
        return preview(parameters['model'])
    sides=((0,1,2,3),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7))
    shells=[[part+1,*[node+8*part for node in side]] for part in range(2) for side in sides]
    return {"ok":True,"nodes":solver.mesh(),"shells":shells,
            "meta":{"source":"compression.k","nodes":16,"shells":len(shells),"parts":{"1":"下试块","2":"上试块"}}}


def case_detail(task_id,case_id):
    path=folder(task_id)
    task=read(task_id)
    case=next((c for c in task["cases"] if c["id"]==case_id),None)
    if case is None:raise ValueError("工况不存在")
    raw=(path/case_id/"compression.k").read_bytes()
    large=len(raw)>32*1024*1024
    source=raw[:65536].decode('utf-8',errors='replace')+'\n\n[文件较大，仅显示开头；请下载完整 K 文件或使用单指令修改。]' if large else raw.decode('utf-8')
    result={"task_id":task_id,"case":case,"source":source,"source_truncated":large,"log":""}
    unit_note=path/case_id/'viewer-units.json'
    if unit_note.is_file():
        info=json.loads(unit_note.read_text('utf-8'))
        if info.get('sha256')==case['sha256'] and info.get('units')=={'length':'m','force':'N','time':'s','mass':'kg','stress':'Pa'}:
            result['viewerUnits']=info
    from tools.instructions import task_plan
    if solver.digest(raw)==case['sha256']:
        plan=task_plan(task_id,case['sha256'])
        if plan:result['keywordPlan']=plan
    if task.get('template')=='imported_keyword_v1':
        from tools.keyword_deck import inspect
        cached=path/case_id/'mesh.json'
        mesh=json.loads(cached.read_text('utf-8')) if cached.is_file() else None
        if not mesh or mesh.get('meta',{}).get('meshVersion')!=2:
            if large:mesh={'ok':False,'nodes':[],'shells':[],'meta':{'meshVersion':2,'previewUnavailable':'模型较大，请使用 LS-PrePost 查看完整模型。'}}
            else:mesh=inspect(result['source'])['mesh']
            atomic(cached,mesh)
        result['mesh']=mesh
    else:result["mesh"]=preview_mesh(case['parameters'])
    if case.get("run"):
        run=path/case["run"]
        result["log"]=log_tail(run)[-10000:]
        result['post_available']=(run/'d3plot').is_file()
        if (run/"curves.json").is_file():result["curves"]=json.loads((run/"curves.json").read_text("utf8"))
    return result


def model_preview_image(task_id, case_id):
    path=folder(task_id); task=read(path.name)
    case=next((c for c in task['cases'] if c['id']==case_id),None)
    if case is None:raise ValueError('未找到指定方案。')
    target=(path/case_id/'compression.k').resolve()
    if not target.is_relative_to(path.resolve()) or not target.is_file():raise ValueError('找不到本次归档的模型。')
    solver_file=solver.solver_path(task['settings']['profile'])
    candidates=sorted(solver_file.parent.glob('lsprepost*/lsprepost*.exe'),reverse=True)
    if not candidates:raise ValueError('未发现已安装的 LS-PrePost。')
    from tools.lspp_preview import model_image
    return model_image(target,case['sha256'],candidates[0],path/case_id)


def interactive_data(task_id,case_id,kind):
    if kind not in ('model','result'):raise ValueError('三维查看类型无效。')
    path=folder(task_id);task=read(path.name)
    case=next((c for c in task['cases'] if c['id']==case_id),None)
    if case is None:raise ValueError('未找到指定方案。')
    from tools import interactive_viewer
    if kind=='model':
        target=(path/case_id/'compression.k').resolve()
        if not target.is_relative_to(path.resolve()) or not target.is_file():raise ValueError('找不到模型文件。')
        return interactive_viewer.model_bundle(target,path/case_id/'web3d-model-v2.bin',case['sha256'])
    if case.get('phase')!='完成' or not case.get('run'):
        raise ValueError('请等待当前工况计算完成后查看云图和动画。')
    run=(path/case['run']).resolve()
    if not run.is_relative_to(path.resolve()) or not (run/'d3plot').is_file():raise ValueError('未找到 d3plot 结果文件。')
    unit=task.get('units',{})
    unit_note=path/case_id/'viewer-units.json'
    if unit_note.is_file():
        info=json.loads(unit_note.read_text('utf-8'))
        if info.get('sha256')==case['sha256'] and info.get('units')=={'length':'m','force':'N','time':'s','mass':'kg','stress':'Pa'}:unit=info['units']
    cache_tag='si' if unit.get('length')=='m' and unit.get('stress')=='Pa' else 'mm' if unit.get('length')=='mm' and unit.get('stress')=='MPa' else 'unknown'
    return interactive_viewer.result_bundle(run/'d3plot',run/('web3d-v3-'+cache_tag+'.bin'),unit.get('stress'),unit.get('length'))


def open_native(args):
    path=folder(args['id']);task=read(path.name)
    case=next((c for c in task['cases'] if c['id']==args.get('case')),None)
    if case is None:raise ValueError('未找到指定方案。')
    kind=args.get('kind','results')
    if kind not in ('model','results'):raise ValueError('查看类型无效。')
    if kind=='results' and not case.get('run'):raise ValueError('此方案还没有求解结果。')
    target=(path/(case['run'] if kind=='results' else case['id'])/('d3plot' if kind=='results' else 'compression.k')).resolve()
    if not target.is_relative_to(path.resolve()) or not target.is_file():raise ValueError('找不到本次归档的模型或结果文件。')
    solver_file=solver.solver_path(task['settings']['profile'])
    candidates=sorted(solver_file.parent.glob('lsprepost*/lsprepost*.exe'),reverse=True)
    if not candidates:raise ValueError('未发现已安装的 LS-PrePost，请在本机安装目录中核对。')
    proc=subprocess.Popen([str(candidates[0]),str(target)],cwd=target.parent,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return {'message':'已启动 LS-PrePost，打开本次归档的'+('计算结果。' if kind=='results' else '模型。'),'pid':proc.pid}


def artifact(task_id,case_id,filename):
    if filename not in FILES:raise ValueError("文件类型不支持")
    path=folder(task_id)
    if case_id=="task":
        if filename not in {"manifest.json","summary.csv","task.json"}:raise ValueError("任务文件无效")
        target=path/filename
    else:
        case=case_detail(task_id,case_id)["case"]
        run=case.get("run")
        target=(path/run/'initialization'/'solver-quality.json' if run and filename=='initialization-quality.json' else
                path/(run if run and filename not in {"parameters.json","original.k","changes.diff"} else case_id)/filename)
        if filename=="compression.k" and not target.is_file():target=path/case_id/filename
    if not target.resolve().is_relative_to(path.resolve()):raise ValueError('结果路径不属于当前任务。')
    return target


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["run"])
    parser.add_argument("task")
    parser.add_argument("mode",choices=["resume","retry"])
    args=parser.parse_args()
    run_task(args.task,args.mode)
