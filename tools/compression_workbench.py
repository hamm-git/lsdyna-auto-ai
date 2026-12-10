"""Local material/contact workbench for a two-block compression benchmark."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

ROOT=Path(__file__).resolve().parents[1]
WORK=ROOT/"runs"/"compression-workbench"
DECK=WORK/"compression.k"
LICENSE_SETTINGS=WORK/"license-settings.json"
LOCK=threading.RLock()
JOBS={}
DEFAULT={"materials":[{"density":7.85e-9,"young":210000.0,"poisson":0.30},{"density":2.70e-9,"young":70000.0,"poisson":0.33}],"contact":{"slave":2,"master":1,"static":0.2,"dynamic":0.15}}
CONTACT="*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE"


def number(value,low,high):
    if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
        raise ValueError("参数超出允许范围")
    return float(value)


def mesh():
    corners=[(0,0),(10,0),(10,10),(0,10)]
    return [[x,y,z] for z in (0,10,10,20) for x,y in corners]


def render(data):
    if 'model' in data:
        from tools.compression_model import render as render_parametric
        return render_parametric(data)
    mats=data["materials"]
    if not isinstance(mats,list) or len(mats)!=2: raise ValueError("需要两个试块的材料")
    cards=["*KEYWORD","*TITLE","Two elastic blocks under prescribed compression (mm, N, s, tonne)",
           "*CONTROL_TERMINATION","0.01","*DATABASE_BINARY_D3PLOT","0.001",
           "*DATABASE_GLSTAT","0.0001","*DATABASE_RCFORC","0.0001","*DATABASE_SPCFORC","0.0001",
           "*DATABASE_NODOUT","0.0001","*DATABASE_HISTORY_NODE","13","*SECTION_SOLID","1,2"]
    for i,m in enumerate(mats,1):
        rho=number(m["density"],1e-15,1e-6)
        E=number(m["young"],1e-3,1e7)
        nu=number(m["poisson"],-0.99,0.499)
        cards.extend(["*PART",["Base block","Upper block"][i-1],f"{i},1,{i}","*MAT_ELASTIC",f"{i},{rho:.12g},{E:.12g},{nu:.12g}"])
    cards+=["*NODE",*[f"{i},{x},{y},{z}" for i,(x,y,z) in enumerate(mesh(),1)],"*ELEMENT_SOLID","1,1,1,2,3,4,5,6,7,8","2,2,9,10,11,12,13,14,15,16"]
    c=data["contact"]
    if {c["slave"],c["master"]}!={1,2} or any(type(c[k]) is not int for k in ("slave","master")):
        raise ValueError("接触两侧须为不同试块")
    fs=number(c["static"],0,2); fd=number(c["dynamic"],0,fs)
    cards += [CONTACT,f"{c['slave']},{c['master']},3,3",f"{fs:.12g},{fd:.12g}","1,1",
              "*SET_NODE_LIST","1","1,2,3,4","*SET_NODE_LIST","2","13,14,15,16",
              "*BOUNDARY_SPC_SET","1,0,1,1,1","*BOUNDARY_SPC_SET","2,0,1,1,0",
              "*DEFINE_CURVE","1","0,0","0.005,-0.01","0.01,-0.01",
              "*BOUNDARY_PRESCRIBED_MOTION_SET","2,3,2,1,1","*END"]
    return ("\n".join(cards)+"\n").encode("ascii")


def parse(raw):
    blocks={}
    current=None
    for line in raw.decode("ascii").splitlines():
        if line.startswith("*"):
            current=[]
            blocks.setdefault(line,[]).append(current)
        elif line and not line.startswith("$") and current is not None: current.append(line)
    mats=[]
    for block in blocks["*MAT_ELASTIC"]:
        _,rho,e,nu=map(float,block[0].split(","))
        mats.append(dict(density=rho,young=e,poisson=nu))
    block,=blocks[CONTACT]
    ss,ms,*_=map(int,block[0].split(","))
    fs,fd=map(float,block[1].split(","))
    result=dict(materials=mats,contact=dict(slave=ss,master=ms,static=fs,dynamic=fd))
    from tools.compression_model import MARKER
    metadata=[line[len(MARKER):] for line in raw.decode('ascii').splitlines() if line.startswith(MARKER)]
    if metadata:
        if len(metadata)!=1:raise ValueError('模型元数据重复。')
        result['model']=json.loads(metadata[0]);mapping={101:2,102:1}
        result['contact'].update(slave=mapping[ss],master=mapping[ms])
    return result


def digest(raw):return hashlib.sha256(raw).hexdigest()


def state():
    raw=DECK.read_bytes()
    latest=max((f for f in WORK.glob("job-*/console.log") if not (f.parent/"engine.txt").exists()),
               key=lambda f:f.stat().st_mtime_ns,default=None)
    return {"values":parse(raw),"revision":digest(raw),"source":raw.decode(),"path":str(DECK),"latestJob":latest.parent.name if latest else "",
            "licenseServer":license_address()}


def save(args):
    with LOCK:
        if args["revision"]!=digest(DECK.read_bytes()):raise ValueError("文件已更新，请重新读取后再保存")
        raw=render(args["values"])
        if render(parse(raw))!=raw:raise ValueError("关键字回读校验失败")
        with tempfile.NamedTemporaryFile(dir=WORK,delete=False) as f:
            f.write(raw)
        Path(f.name).replace(DECK)
        return state()


def solver_path(profile="smp"):
    if profile not in ("smp","smp_sp","msmpi"):raise ValueError("未知 LS-DYNA 启动方式")
    filename="lsdyna_mpp_sp_msmpi.exe" if profile=="msmpi" else "lsdyna_sp.exe" if profile=="smp_sp" else "lsdyna_dp.exe"
    folders=[Path(os.environ[k]) for k in sorted(os.environ,reverse=True) if re.fullmatch(r"AWP_ROOT\d+",k)]
    folders.append(Path(r"C:\Program Files\ANSYS Inc\v242"))
    for base in folders:
        path=base/"ansys/bin/winx64"/filename
        if path.is_file():return path
    raise ValueError("找不到 Ansys LS-DYNA 求解器："+filename)


def launch_command(solver,profile,run,ncpu=1,memory="20m"):
    if type(ncpu) is not int or not 1<=ncpu<=max(os.cpu_count() or 1,1):
        raise ValueError("CPU 数量必须为本机逻辑核数范围内的正整数")
    if not isinstance(memory,str) or not re.fullmatch(r"[1-9][0-9]{0,7}[mkMK]?",memory):
        raise ValueError("内存参数应为正整数及可选 m/k 后缀")
    if profile=="smp":return [str(solver),"i=compression.k",f"ncpu={ncpu}",f"memory={memory}"]
    base=solver.parents[3]
    script=solver.parent/"lsprepost411/LS-Run/lsdynamsvar.bat"
    if profile=="smp_sp":
        if not script.is_file():raise ValueError("未找到 LS-Run 环境脚本。")
        if any(any(c in p for c in '"%\r\n') for p in (str(script),str(solver))):raise ValueError('安装路径包含无法用于批处理的字符。')
        command='\r\n'.join(('@echo off','setlocal',f'call "{script}"','if errorlevel 1 exit /b %errorlevel%',f'"{solver}" i=compression.k ncpu={ncpu} memory={memory}','exit /b %errorlevel%',''))
        (run/'launch.cmd').write_text(command,encoding='mbcs')
        return [os.environ.get('COMSPEC',r'C:\Windows\System32\cmd.exe'),'/d','/c','launch.cmd']
    mpi=base/"tp/MPI/Microsoft/10.1.12498.18/winx64/Bin/mpiexec.exe"
    if not script.is_file() or not mpi.is_file():
        raise ValueError("LS-Run MS-MPI 环境脚本或启动器缺失")
    # Paths come from the installed solver tree, never from shell text supplied
    # by the browser. The test uses one MPI rank.
    paths=(str(base),str(script),str(mpi),str(solver))
    if any(any(c in p for c in '"%\r\n') for p in paths):
        raise ValueError("安装路径包含无法用于批处理的字符")
    command='\r\n'.join((
        "@echo off","setlocal",f'set "AWP_ROOT242={base}"',
        f'call "{script}"',"if errorlevel 1 exit /b %errorlevel%",
        f'"{mpi}" -np {ncpu} -aa -a "{solver}" i=compression.k memory={memory}',
        "exit /b %errorlevel%",""))
    (run/"launch.cmd").write_text(command,encoding="mbcs")
    return [os.environ.get("COMSPEC",r"C:\Windows\System32\cmd.exe"),"/d","/c","launch.cmd"]


def validate_address(address):
    if not isinstance(address,str):raise ValueError("许可服务器地址应为文本")
    address=address.strip()
    if address:
        match=re.fullmatch(r"([0-9]{1,5})@([a-zA-Z0-9][a-zA-Z0-9.-]{0,252})",address)
        if not match or not 1<=int(match[1])<=65535:
            raise ValueError("许可服务器格式为 端口@主机名")
    return address


def license_address():
    if LICENSE_SETTINGS.is_file():
        settings=json.loads(LICENSE_SETTINGS.read_text(encoding="utf8"))
        return validate_address(settings["server"])
    return os.environ.get("ANSYSLMD_LICENSE_FILE","")


def save_license(args):
    address=validate_address(args.get("server"))
    with LOCK:
        with tempfile.NamedTemporaryFile("w",dir=WORK,encoding="utf8",delete=False) as f:
            json.dump({"server":address},f)
        Path(f.name).replace(LICENSE_SETTINGS)
    return {"server":address}


def inspect_license(args):
    address=validate_address(args.get("server",license_address()))
    solver=solver_path(args.get("profile","msmpi"))
    env={**os.environ,"ANSYSLMD_LICENSE_FILE":address,"LSTC_LICENSE":"ansys"}
    check=license_diagnostic(env,solver)
    utility=solver.parents[3]/"licensingclient/winx64/lmutil.exe"
    if not address:
        return {**check,"message":"请提供许可管理员给出的端口@服务器名","output":""}
    try:
        proc=subprocess.run([str(utility),"lmstat","-f","dyna","-c",address],env=env,capture_output=True,timeout=12,
                            creationflags=subprocess.CREATE_NO_WINDOW)
        output=(proc.stdout+proc.stderr).decode(errors="replace")
        if re.search(r"-97\s*,",output) or "vendor daemon is down" in output.lower():
            message="厂商进程未提供许可（FlexNet -97）"
        elif re.search(r"Users of dyna:",output,re.I):
            message="已查询到 dyna 功能，签出结果以实际求解为准"
        else:
            message="未确认 dyna 功能可用，请查看检查输出"
    except subprocess.TimeoutExpired:
        output="lmstat 查询超过 12 秒";message="许可查询超时"
    except OSError as exc:
        output=str(exc);message="许可检查工具未能运行"
    return {**check,"message":message,"output":output[-8000:]}


def license_diagnostic(env, solver):
    """Test the configured FlexNet TCP endpoints; checkout is verified by the solver."""
    endpoints=[]
    for entry in env.get("ANSYSLMD_LICENSE_FILE","").split(";"):
        match=re.fullmatch(r"(\d+)@([\w.-]+)",entry.strip())
        if not match:continue
        port,host=match.groups()
        if not 0<int(port)<65536:continue
        try:
            with socket.create_connection((host,int(port)),timeout=2):pass
            outcome="端口可连接（未验证许可签出）"
        except OSError as exc:
            code=getattr(exc,"winerror",None) or exc.errno
            outcome={10013:"当前进程无权连接",10061:"目标拒绝连接",10060:"连接超时"}.get(code,"连接失败")
            outcome+=f"（{code}）"
        endpoints.append(f"{host}:{port}：{outcome}")
    return {"mode":env.get("LSTC_LICENSE",""),"endpoints":endpoints,"solver":str(solver)}


def start_lsdyna(raw,args,run):
    profile=args.get("profile","msmpi")
    solver=solver_path(profile)
    env=os.environ.copy()
    address=validate_address(args.get("licenseServer",license_address()))
    if address:
        env["ANSYSLMD_LICENSE_FILE"]=address
        env["LSTC_LICENSE"]="ansys"
    if env.get("LSTC_LICENSE","").lower()=="ansys":env["LSTC_LICENSE"]="ansys"
    env.pop("NOLICENSECHECK",None)
    libs=[str(d.parent) for lib,dll in (("IntelCompiler","libifcoremd.dll"),("IntelMKL","mkl_core.dll")) for d in (solver.parents[3]/"tp"/lib).glob("*/winx64/"+dll)]
    env["PATH"]=os.pathsep.join(libs+[env["PATH"]])
    client=solver.parents[3]/"licensingclient"/"winx64"
    if (client/"ansyscl.exe").is_file():env["PATH"]=str(client)+os.pathsep+env["PATH"]
    scratch=run/"temp"
    scratch.mkdir()
    env.update(TEMP=str(scratch),TMP=str(scratch))
    diagnostic=license_diagnostic(env,solver)
    (run/"license-check.json").write_text(json.dumps(diagnostic,ensure_ascii=False),encoding="utf8")
    (run/"compression.k").write_bytes(raw)
    command=launch_command(solver,profile,run,args.get("ncpu",1),args.get("memory","20m"))
    (run/"launch.json").write_text(json.dumps({"profile":profile,"solver":str(solver),"mpi_ranks":args.get("ncpu",1),"command":command}),encoding="utf8")
    with (run/"console.log").open("wb") as log:
        proc=subprocess.Popen(command,cwd=run,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    return proc


def submit(args):
    from tools.batch_tasks import engine_lock
    guard=engine_lock()
    guard.__enter__()
    try:
        result=_submit_single(args)
        proc=JOBS[result["job"]]
    except BaseException:
        guard.__exit__(*sys.exc_info())
        raise
    def release_when_finished():
        try:proc.wait()
        finally:guard.__exit__(None,None,None)
    threading.Thread(target=release_when_finished,daemon=True).start()
    return result


def _submit_single(args):
    with LOCK:
        raw=DECK.read_bytes()
        if args["revision"]!=digest(raw):raise ValueError("待提交版本已变化，请重新读取")
        if raw!=render(parse(raw)):raise ValueError("该文件已被外部修改，无法按试块基准核验")
        if any(p.poll() is None for p in JOBS.values()):raise ValueError("已有任务正在运行")
        engine=args.get("engine","lsdyna")
        if engine=="local_hex8":
            run=Path(tempfile.mkdtemp(prefix="job-",dir=WORK))
            (run/"compression.k").write_bytes(raw)
            (run/"engine.txt").write_text(engine,encoding="ascii")
            with (run/"console.log").open("wb") as log:
                proc=subprocess.Popen([sys.executable,"-m","tools.local_compression",str(run)],cwd=ROOT,
                                      stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
            JOBS[run.name]=proc
            return {"job":run.name,"revision":digest(raw),"engine":engine}
        if engine!="lsdyna":raise ValueError("未知求解器")
        run=Path(tempfile.mkdtemp(prefix="job-",dir=WORK))
        proc=start_lsdyna(raw,args,run)
        JOBS[run.name]=proc
        return {"job":run.name,"revision":digest(raw)}


def status(job):
    if not re.fullmatch(r"job-[a-z0-9_]+",job):raise ValueError("无效任务号")
    run=WORK/job
    if not (run/"console.log").is_file():raise ValueError("未找到本次提交记录")
    with (run/"console.log").open("rb") as f:
        f.seek(max(0,(run/"console.log").stat().st_size-15000));log=f.read().decode(errors="replace")
    for name in ("d3hsp","mes0000","messag"):
        path=run/name
        if path.is_file():
            with path.open("rb") as f:
                f.seek(max(0,path.stat().st_size-15000))
                log+="\n["+name+"]\n"+f.read().decode(errors="replace")
    proc=JOBS.get(job)
    code=proc.poll() if proc else None
    flat="".join(log.lower().split())
    result=None
    launch_file=run/"launch.json"
    launch=json.loads(launch_file.read_text(encoding="utf8")) if launch_file.is_file() else None
    engine="local_hex8" if (run/"engine.txt").is_file() else "lsdyna"
    if proc and code is None:phase="运行中"
    elif engine=="local_hex8" and "LOCAL_STATIC_COMPLETED" in log and code in (0,None) and (run/"result.json").is_file():
        result=json.loads((run/"result.json").read_text(encoding="utf8"))
        phase="正常结束"
    elif engine=="local_hex8":phase="求解失败" if proc or "Traceback" in log else "进程状态未知"
    elif "invalid hostid in collect result" in log.lower():phase="MPI 启动失败"
    elif "[license/error]" in log.lower() or "error70022" in flat:phase="许可错误"
    elif "errortermination" in flat:phase="求解失败"
    elif "normaltermination" in flat and code in (0,None):
        phase="正常结束" if all((run/n).is_file() and (run/n).stat().st_size>0 for n in ("d3plot","glstat")) else "正常终止但缺少结果文件"
    elif not proc and "errortermination" not in flat:phase="进程状态未知"
    else:phase="求解失败"
    check=run/"license-check.json"
    vendor_down=bool(re.search(r"FlexNet Licensing error:\s*-97\b",log,re.I))
    detail=("FlexNet 返回 -97：许可管理器可达，但厂商进程未能提供 dyna 许可。请查该服务器的 FlexNet 日志，或使用管理员提供的有效服务器地址。" if vendor_down else "")
    if phase=="MPI 启动失败":detail="MS-MPI 返回 invalid hostid in collect result，尚未进入 LS-DYNA 求解。请在正常 Windows 桌面会话提交，并查看本次 launch.cmd。"
    return {"phase":phase,"launch":launch,"engine":engine,"result":result,"detail":detail,"exit":code,"log":log[-6500:],"path":str(run),"files":sorted(p.name for p in run.iterdir() if p.is_file()),
            "license":json.loads(check.read_text(encoding="utf8")) if check.is_file() else None}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,code,data,mime="application/json; charset=utf-8"):
        if not isinstance(data,bytes):data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.end_headers();self.wfile.write(data)
    def authorized(self):
        return self.headers.get("Host")==f"127.0.0.1:{self.server.server_port}"
    def do_GET(self):
        if not self.authorized():return self.send(403,{})
        path=unquote(urlsplit(self.path).path)
        try:
            match=re.fullmatch(r'/api/instructions/(command-[a-f0-9]{12})',path)
            if match:
                from tools.instructions import inspect
                return self.send(200,inspect(match[1]))
            if path=='/api/workbench/info':
                return self.send(200,{'apiVersion':4,'parserRevision':17,'capabilities':['single_instruction','imported_instruction','codex_chatgpt','parametric_compression','keyword_import','keyword_edit','keyword_acceptance','large_keyword_decks','johnson_cook_shear','eroding_contact','velocity_scale','boundary_spc_set','control_termination','import_l0_l1_l2','folder_include','complete_surface','batch_solver','binout_results','gpt_settings']})
            if path=="/api/workbench/template":
                from tools.compression_model import preview,DEFAULT as model_default
                return self.send(200,{"name":"试块压缩","mesh":preview(),'defaults':model_default})
            if path=="/api/gpt/settings":
                from tools.gpt_settings import configuration
                return self.send(200,configuration())
            match=re.fullmatch(r'/api/gpt/checks/(keyword-check-[0-9a-f]{12})/(report\.json|report\.html|input\.k|edited\.k|changes\.diff)',path)
            if match:
                from tools.keyword_acceptance import artifact as check_artifact
                target=check_artifact(*match.groups())
                if not target.is_file():return self.send(404,{})
                mime='text/html; charset=utf-8' if target.suffix=='.html' else 'application/json; charset=utf-8' if target.suffix=='.json' else 'text/plain; charset=utf-8'
                return self.send(200,target.read_bytes(),mime)
            if path.startswith("/api/batches") or path.startswith("/batch-files/"):
                from tools import batch_tasks as batch
                if path=="/api/batches":return self.send(200,batch.list_tasks())
                if path=="/api/batches/config":
                    from tools.task_intent import configuration
                    return self.send(200,configuration())
                match=re.fullmatch(r"/api/batches/(batch-[0-9a-f]{12})/(case-[0-9]{4})/model-preview\.png",path)
                if match:
                    image=batch.model_preview_image(match[1],match[2])
                    return self.send(200,image.read_bytes(),"image/png")
                match=re.fullmatch(r"/api/batches/(batch-[0-9a-f]{12})/(case-[0-9]{4})/(model|result)-3d\.bin",path)
                if match:
                    artifact=batch.interactive_data(match[1],match[2],match[3])
                    return self.send(200,artifact.read_bytes(),"application/octet-stream")
                match=re.fullmatch(r"/api/batches/(batch-[0-9a-f]{12})(?:/(case-[0-9]{4}))?",path)
                if match:return self.send(200,batch.case_detail(match[1],match[2]) if match[2] else batch.inspect_task(match[1]))
                match=re.fullmatch(r"/batch-files/(batch-[0-9a-f]{12})/(task|case-[0-9]{4})/([a-z0-9.-]+)",path)
                if match:
                    target=batch.artifact(*match.groups())
                    if target.is_file():return self.send(200,target.read_bytes(),"application/octet-stream")
                return self.send(404,{})
            if path=="/api/compression":return self.send(200,state())
            artifact=re.fullmatch(r"/results/(job-[a-z0-9_]+)/(result\.json|force-displacement\.csv|compression\.k)",path)
            if artifact:
                target=WORK/artifact[1]/artifact[2]
                if not target.is_file():return self.send(404,{})
                return self.send(200,target.read_bytes(),"application/octet-stream")
            if path.startswith("/api/job/"):return self.send(200,status(path.split("/")[-1]))
            if path=="/compression.k":return self.send(200,DECK.read_bytes(),"application/octet-stream")
            rel=path.lstrip("/") or "workbench.html"
            target=(ROOT/rel).resolve()
            static=(target == (ROOT/"workbench.html") or target.is_relative_to(ROOT/"panel_data") and target.suffix in (".js",".css"))
            beam_output=(target.parent.parent==ROOT/"runs" and target.parent.name.startswith("beam-") and target.name in {"model.json","result.json","displacement.csv"})
            if not (static or beam_output) or not target.is_file():return self.send(404,{})
            self.send(200,target.read_bytes(),{".js":"text/javascript", ".css":"text/css", ".html":"text/html", ".json":"application/json", ".csv":"text/csv"}[target.suffix]+"; charset=utf-8")
        except (OSError,ValueError,KeyError) as e:self.send(400,{"error":str(e)})
    def do_POST(self):
        if not self.authorized() or self.headers.get("Origin")!="http://"+self.headers["Host"]:return self.send(403,{})
        try:
            size=int(self.headers.get("Content-Length","0"))
            maximum=320*1024*1024 if self.path.startswith('/api/deck/') or self.path in ('/api/batches/create','/api/batches/preview') else 16000
            if not 0<size<=maximum:raise ValueError("请求大小无效")
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict):raise ValueError('请求内容必须是对象。')
            if self.path=='/api/instructions':
                from tools.instructions import start
                return self.send(200,start(data))
            if self.path.startswith('/api/deck/'):
                from tools import keyword_deck as deck
                if self.path=='/api/deck/inspect':
                    text=deck.flatten(data['files'],data['root']) if 'files' in data else data['text']
                    return self.send(200,{**deck.inspect(text),'text':text})
                if self.path=='/api/deck/edit':return self.send(200,deck.edit(data['text'],data['edits']))
                if self.path=='/api/deck/interpret':
                    from tools.task_intent import interpret_deck
                    return self.send(200,interpret_deck(data))
            if self.path=="/api/gpt/settings":
                from tools.gpt_settings import save as save_gpt
                return self.send(200,save_gpt(data))
            if self.path=="/api/gpt/check":
                from tools.task_intent import check_connection
                return self.send(200,check_connection(data))
            if self.path=="/api/gpt/check-keywords":
                from tools.keyword_acceptance import run as check_keywords
                return self.send(200,check_keywords())
            if self.path=="/api/batches/interpret":
                from tools.task_intent import interpret
                return self.send(200,interpret(data))
            if self.path.startswith("/api/batches/"):
                from tools import batch_tasks as batch
                actions={"/api/batches/preview":batch.preview,"/api/batches/create":batch.create,
                         "/api/batches/start":batch.queue,"/api/batches/stop":batch.stop,
                         "/api/batches/update":batch.update_case,"/api/batches/select":batch.select_task,
                         "/api/batches/extract":batch.reextract,"/api/batches/open":batch.open_native}
                action=actions.get(self.path)
                if action:return self.send(200,action(data))
                return self.send(404,{})
            if self.path=="/api/save":return self.send(200,save(data))
            if self.path=="/api/license/save":return self.send(200,save_license(data))
            if self.path=="/api/license/check":return self.send(200,inspect_license(data))
            if self.path=="/api/submit":return self.send(200,submit(data))
            self.send(404,{})
        except (ValueError,KeyError,TypeError,OSError,IndexError) as e:self.send(400,{"error":str(e)})


def initialize():
    WORK.mkdir(exist_ok=True,parents=True)
    if not DECK.exists():
        try:
            with DECK.open("xb") as f:f.write(render(DEFAULT))
        except FileExistsError:pass


def main():
    initialize()
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    url=f"http://127.0.0.1:{server.server_port}/workbench.html"
    webbrowser.open(url)
    print("Workbench: "+url,flush=True)
    server.serve_forever()


if __name__=="__main__":
    # pythonw keeps the engineering entry point free of a terminal window.
    # Startup failures remain visible in a dialog and a local diagnostic log.
    startup_log=ROOT/"runs"/"workbench-startup.log"
    startup_log.parent.mkdir(parents=True,exist_ok=True)
    if sys.stdout is None:sys.stdout=startup_log.open("a",encoding="utf8",buffering=1)
    if sys.stderr is None:sys.stderr=sys.stdout
    try:
        main()
    except Exception:
        import ctypes
        import traceback
        with startup_log.open("a",encoding="utf8") as stream:traceback.print_exc(file=stream)
        ctypes.windll.user32.MessageBoxW(None,"工作台未能启动。请将启动日志交给管理员检查。\n"+str(startup_log),"仿真工作台",0x10)
