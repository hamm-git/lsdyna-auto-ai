"""Interactive control panel for the 10 mm uniaxial elastic benchmark."""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import tkinter as tk
from tkinter import ttk, messagebox

ROOT = Path(__file__).resolve().parent.parent
SOLVER = Path(os.environ.get("AWP_ROOT242", r"C:\Program Files\ANSYS Inc\v242")) / "ansys/bin/winx64/lsdyna_dp.exe"
RUNS = ROOT / "runs"
TEMPLATE = Path(__file__).with_name("cube.k")
BG, INK, MUTED, BLUE = "#f2f5f8", "#203244", "#556878", "#007b88"


class Panel:
    def __init__(self, root):
        self.root = root
        root.title("仿真工作台 · 弹性拉伸")
        root.geometry("980x690")
        root.minsize(800, 580)
        root.configure(bg=BG)
        self.proc = self.folder = self.log = None
        self.samples = []
        self.disp = tk.DoubleVar(value=0.01)
        self.young = tk.StringVar(value="210000")
        self.phase = tk.StringVar(value="待提交")
        self.values = tk.StringVar()
        self.view = tk.StringVar(value="等轴测")
        hdr = tk.Frame(root, bg=INK, padx=20, pady=12)
        hdr.pack(fill="x")
        tk.Label(hdr, text="仿真工作台", fg="white", bg=INK, font=("Microsoft YaHei UI", 18, "bold")).pack(side="left")
        tk.Label(hdr, text="LS-DYNA  /  单轴拉伸", fg="#c0d6df", bg=INK).pack(side="right")
        body = ttk.Panedwindow(root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=14, pady=12)
        left, right = ttk.Frame(body, padding=12), ttk.Frame(body, padding=8)
        body.add(left, weight=0)
        body.add(right, weight=1)
        ttk.Label(left, text="工况参数", font=("Microsoft YaHei UI",13,"bold")).pack(anchor="w")
        for line in ("立方体边长   10 mm", "单元   8 节点实体", "左端固定 · 右端轴向加载"):
            ttk.Label(left, text=line).pack(anchor="w",pady=3)
        ttk.Separator(left).pack(fill="x",pady=14)
        ttk.Label(left,text="弹性模量 E（MPa）").pack(anchor="w")
        self.entry = ttk.Entry(left,textvariable=self.young,width=19)
        self.entry.pack(fill="x",pady=6)
        ttk.Label(left,text="加载端位移（mm）").pack(anchor="w",pady=(10,0))
        self.slider = tk.Scale(left,from_=0.001,to=0.02,resolution=0.001,orient="horizontal",variable=self.disp,length=195)
        self.slider.pack(fill="x")
        ttk.Label(left,text="线弹性解析参考",foreground=MUTED).pack(anchor="w",pady=(18,2))
        ttk.Label(left,textvariable=self.values,justify="left").pack(anchor="w")
        self.go = ttk.Button(left,text="运行 LS-DYNA",command=self.submit)
        self.go.pack(fill="x",pady=(20,5))
        self.open_btn=ttk.Button(left,text="打开本次结果目录",command=lambda: os.startfile(self.folder),state="disabled")
        self.open_btn.pack(fill="x")
        bar=ttk.Frame(right); bar.pack(fill="x")
        ttk.Label(bar,text="模型与边界条件",font=("Microsoft YaHei UI",12,"bold")).pack(side="left")
        for v in ("等轴测","正视","位移曲线"):
            ttk.Radiobutton(bar,text=v,value=v,variable=self.view,command=self.draw).pack(side="right")
        self.canvas=tk.Canvas(right,bg="#f8fafc",highlightthickness=1,highlightbackground="#c9d4da",height=265)
        self.canvas.pack(fill="both",expand=True,pady=6)
        self.canvas.bind("<Configure>",lambda _:self.draw())
        ttk.Label(right,text="求解记录",font=("Microsoft YaHei UI",11,"bold")).pack(anchor="w")
        ttk.Label(right,textvariable=self.phase,foreground=BLUE,wraplength=540).pack(anchor="w",pady=4)
        self.console=tk.Text(right,height=7,wrap="word",font=("Consolas",9),bg="#182936",fg="#d9e8eb",state="disabled")
        self.console.pack(fill="x")
        for variable in (self.young,self.disp):
            variable.trace_add("write",lambda *_:self.draw())
        self.draw()
        root.protocol("WM_DELETE_WINDOW",self.close)

    def draw(self):
        d=self.disp.get()
        try:
            e=float(self.young.get())
            if not 0 < e <= 1000000: raise ValueError()
            self.values.set(f"轴向应力   {e*d/10:.2f} MPa\n支反力幅值   {e*d*10:.2f} N")
        except ValueError:
            self.values.set("请输入有效弹性模量")
        c=self.canvas
        c.delete("all")
        w,h=c.winfo_width(),c.winfo_height()
        if min(w,h)<20:return
        if self.view.get()=="位移曲线":
            c.create_text(14,16,anchor="nw",text="节点 2 · X 位移（LS-DYNA nodout）",fill=INK)
            if len(self.samples)<2:
                c.create_text(w/2,h/2,text="等待求解器输出节点位移",fill=MUTED)
                return
            tmax=max(t for t,_ in self.samples)
            umax=max(abs(u) for _,u in self.samples) or 1
            if tmax<=0:return
            x0,y0=65,h-42
            c.create_line(x0,42,x0,y0,w-26,y0,fill=INK)
            points=[a for t,u in self.samples for a in (x0+t/tmax*(w-96),y0-u/umax*(h-96))]
            c.create_line(*points,width=3,fill=BLUE)
            c.create_text(x0-5,54,text=f"{umax:.4g}",anchor="e")
            c.create_text(w-26,y0+15,text=f"{tmax*1000:.4g} ms",anchor="e")
            c.create_text(x0,y0+15,text="0",anchor="w")
            c.create_text(x0-5,38,text="mm",anchor="e")
            return
        scale=min(w/4.4,h/2.4)
        ox,oy=w*.27,h*.70
        iso=self.view.get()=="等轴测"
        def point(x,y,z):
            return ox+scale*(x+(.48*y if iso else 0)),oy-scale*(z+(.29*y if iso else 0))
        def face(vertices,color):
            c.create_polygon(*[a for pt in vertices for a in point(*pt)],fill=color,outline=INK,width=2)
        end=1+d*10
        face([(0,0,0),(end,0,0),(end,0,1),(0,0,1)],"#dbeaf0")
        if iso:
            face([(0,0,1),(end,0,1),(end,1,1),(0,1,1)],"#e9f2f5")
            face([(end,0,0),(end,1,0),(end,1,1),(end,0,1)],"#b5d9df")
        for z in (.15,.5,.85):
            x,y=point(0,0,z);c.create_polygon(x,y,x-10,y-6,x-10,y+6,fill=INK)
            x,y=point(end,0,z);c.create_line(x,y,x+33,y,arrow="last",fill=BLUE,width=3)
        c.create_text(14,16,anchor="nw",text="位移示意（放大 100 倍）",fill=MUTED)
        c.create_text(ox,oy+20,text="固定端",fill=INK)
        x,y=point(end,0,0);c.create_text(x+18,y+20,text=f"+{d:.3f} mm",fill=BLUE)

    def submit(self):
        try:
            e=float(self.young.get())
            if not 0<e<=1000000:raise ValueError()
        except ValueError:
            messagebox.showerror("参数检查","弹性模量应大于 0 且不超过 1000000 MPa。");return
        self.folder=Path(tempfile.mkdtemp(prefix="elastic-panel-",dir=RUNS))
        self.samples=[]
        self.draw()
        deck=TEMPLATE.read_text("ascii").replace("210000,0.0",f"{e:.9g},0.0").replace(",0.01\n",f",{self.disp.get():.9g}\n")
        (self.folder/"elastic.k").write_text(deck,encoding="ascii")
        env=os.environ.copy()
        base=SOLVER.parents[3]
        libs=[str(f.parent) for group,file in (("IntelCompiler","libifcoremd.dll"),("IntelMKL","mkl_core.dll")) for f in (base/"tp"/group).glob("*/winx64/"+file)]
        env["PATH"]=os.pathsep.join(libs+[env["PATH"]])
        self.log=(self.folder/"solver-console.log").open("wb")
        self.open_btn.configure(state="normal")
        try:
            self.proc=subprocess.Popen([str(SOLVER),"i=elastic.k","ncpu=1"],cwd=self.folder,env=env,stdout=self.log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            self.log.close(); self.phase.set(str(exc));return
        for widget in (self.go,self.entry,self.slider):widget.configure(state="disabled")
        self.phase.set("求解进程已启动，等待读取结果…")
        self.poll()

    def poll(self):
        path=self.folder/"solver-console.log"
        with path.open("rb") as stream:
            stream.seek(max(0,path.stat().st_size-8000))
            tail=stream.read().decode("utf8","replace")
        self.console.configure(state="normal");self.console.delete("1.0","end")
        self.console.insert("1.0",tail[-4500:]);self.console.see("end");self.console.configure(state="disabled")
        code=self.proc.poll()
        if code is None:self.root.after(650,self.poll);return
        self.log.close()
        for widget in (self.go,self.entry,self.slider):widget.configure(state="normal")
        completed="normaltermination" in "".join(tail.lower().split())
        if code==0 and completed:
            history=self.folder/"nodout"
            if history.is_file():
                stamp=None
                for line in history.read_text(errors="replace").splitlines():
                    time_match=re.search(r"at time\s+([\d.+Ee-]+)",line)
                    if time_match:stamp=float(time_match[1])
                    row=re.match(r"^\s*2\s+([+-]?[\d.]+(?:[Ee][+-]?\d+)?)",line)
                    if row and stamp is not None:
                        self.samples.append((stamp,float(row[1])));stamp=None
            self.phase.set("正常结束 · "+str(self.folder.name))
            self.view.set("位移曲线")
            self.draw()
        elif "[license/error]" in tail.lower():
            self.phase.set("未取得 ANSYS 许可证，求解已停止。下方为本次许可日志。")
        else:
            self.phase.set(f"求解未完成（退出码 {code}）。请查看下方日志。")
        self.proc=None

    def close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno("退出","求解仍在运行，结束本次求解并关闭窗口？"):return
            self.proc.terminate()
        self.root.destroy()


if __name__=="__main__":
    root=tk.Tk()
    Panel(root)
    root.mainloop()
