"""Small-deflection static FE analysis of a uniform rectangular cantilever."""
import argparse
import csv
import hashlib
import json
import math
import tempfile
from pathlib import Path

import numpy as np

from .select_case import OUT, ROOT, publish

FIELDS = ("length_mm", "width_mm", "height_mm", "young_mpa", "downward_load_n")
TOOL = {
    "name": "simulate_cantilever",
    "description": "Build and solve a rectangular cantilever under a downward tip load. Publishes the model and results to the project panel.",
    "inputSchema": {"type":"object", "required":list(FIELDS), "additionalProperties":False,
                    "properties":{key:{"type":"number","exclusiveMinimum":0} for key in FIELDS}},
}


def solve(length_mm, width_mm, height_mm, young_mpa, downward_load_n):
    params = dict(zip(FIELDS, (length_mm,width_mm,height_mm,young_mpa,downward_load_n)))
    if any(type(v) not in (float,int) or not math.isfinite(v) or v<=0 for v in params.values()):
        raise ValueError("尺寸、弹性模量和向下载荷必须是有限正数")
    L,b,h,E,F = params.values()
    inertia=b*h**3/12
    reference=F*L**3/(3*E*inertia)
    if L/h < 10 or reference/L > .05:
        raise ValueError("当前小挠度细长梁模型适用于长高比至少 10、预估挠度不超过梁长 5% 的工况")
    count=20
    dx=L/count
    local=E*inertia/dx**3*np.array([[12,6*dx,-12,6*dx],[6*dx,4*dx**2,-6*dx,2*dx**2],
                                    [-12,-6*dx,12,-6*dx],[6*dx,2*dx**2,-6*dx,4*dx**2]])
    size=2*(count+1)
    stiffness=np.zeros((size,size))
    load=np.zeros(size)
    load[-2]=-F
    for element in range(count):
        dofs=slice(2*element,2*element+4)
        stiffness[dofs,dofs]+=local
    u=np.zeros(size)
    u[2:]=np.linalg.solve(stiffness[2:,2:],load[2:])
    reaction=stiffness@u-load
    stress=abs(reaction[1])*h/(2*inertia)
    if not np.allclose([u[-2],reaction[0],reaction[1]],[-reference,F,F*L],rtol=1e-7,atol=0):
        raise ArithmeticError("解析解或支座平衡复核失败")
    rows=[[i*dx,float(u[2*i]),float(u[2*i+1])] for i in range(count+1)]
    metrics={"tip_mm":float(u[-2]),"root_mpa":float(stress),"reaction_n":float(reaction[0]),"reference_mm":-reference}
    folder=Path(tempfile.mkdtemp(prefix="beam-",dir=ROOT/"runs"))
    (folder/"model.json").write_text(json.dumps({"parameters":params,"elements":count,"fixed_node":0,"load_node":count},indent=2))
    (folder/"result.json").write_text(json.dumps(metrics,indent=2))
    with (folder/"displacement.csv").open("w",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["x_mm","vertical_displacement_mm","rotation_rad"]);writer.writerows(rows)
    nodes=[]
    deformed=[]
    shells=[[1,0,1,2,3]]
    for i,(x,w,theta) in enumerate(rows):
        for y,z in ((-b/2,-h/2),(b/2,-h/2),(b/2,h/2),(-b/2,h/2)):
            nodes.append([x,y,z])
            deformed.append([x-z*theta,y,z+w])
        if i:
            for j in range(4):
                k=(j+1)%4
                shells.append([1,4*(i-1)+j,4*(i-1)+k,4*i+k,4*i+j])
    shells.append([1,*range(count*4,count*4+4)])
    mesh={"ok":True,"nodes":nodes,"shells":shells,"meta":{"parts":{"1":"矩形悬臂梁"},"nodes":len(nodes),
          "shells":len(shells),"source":"model.json","generated_from":"model.json","run_dir":folder.name}}
    data={"kind":"beam","name":folder.name,"status":"计算完成，已通过解析解和支座平衡复核",
          "mesh":mesh,"deformed":deformed,"total":count+1,"params":params,"metrics":metrics,"files":["model.json","displacement.csv","result.json"]}
    content="window.ARCHIVE="+json.dumps(data,separators=(",",":"))+";"
    file="BEAM-"+hashlib.sha256(content.encode()).hexdigest()[:16]+".js"
    OUT.mkdir(exist_ok=True)
    publish(OUT/file,content)
    publish(OUT/"active.js","window.activeCase="+json.dumps(file)+";")
    return {"run":folder.name,**metrics}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for key in FIELDS:parser.add_argument(key,type=float)
    print(json.dumps(solve(**vars(parser.parse_args())),indent=2))
