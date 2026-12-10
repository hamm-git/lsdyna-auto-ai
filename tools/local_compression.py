"""Symmetry-reduced 3-D linear elastic contact for the two-block benchmark only."""
import csv
import itertools
import json
import math
from pathlib import Path

import numpy as np


def hex_stiffness(xyz, material):
    signs=np.array([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],
                    [-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]],dtype=float)
    E,nu=material["young"],material["poisson"]
    mu=E/(2*(1+nu))
    lam=E*nu/((1+nu)*(1-2*nu))
    C=np.diag([2*mu]*3+[mu]*3)
    C[:3,:3]+=lam
    stiffness=np.zeros((24,24))
    for point in itertools.product((-1/math.sqrt(3),1/math.sqrt(3)),repeat=3):
        factor=1+signs*point
        natural=np.column_stack([signs[:,i]*factor[:,(i+1)%3]*factor[:,(i+2)%3]/8 for i in range(3)])
        jac=xyz.T@natural
        grad=natural@np.linalg.inv(jac)
        B=np.zeros((6,24))
        for node,(x,y,z) in enumerate(grad):
            B[:,3*node:3*node+3]=((x,0,0),(0,y,0),(0,0,z),(y,x,0),(0,z,y),(z,0,x))
        stiffness+=B.T@C@B*np.linalg.det(jac)
    return stiffness


def calculate(materials, contact, xyz, displacement):
    # Four matching corners per interface. In this symmetric test they carry
    # equal normal forces and move radially in plane. The clamped end faces
    # cannot translate laterally. Both interface faces share the same z DOF.
    K=np.zeros((48,48))
    for part,m in enumerate(materials):
        sl=slice(24*part,24*(part+1))
        K[sl,sl]=hex_stiffness(xyz[8*part:8*(part+1)],m)
    modes=np.zeros((48,3))
    imposed=np.zeros(48)
    imposed[38::3]=-displacement
    for side in (0,1):
        for node in range(4+4*side,8+4*side):
            radial=(xyz[node,:2]-xyz[:4,:2].mean(axis=0))
            modes[3*node:3*node+2,side]=radial/np.linalg.norm(radial)
            modes[3*node+2,2]=1.
    H=modes.T@K@modes
    f=modes.T@K@imposed
    tie=np.array([[1.,0.],[1.,0.],[0.,1.]])
    stick=tie@np.linalg.solve(tie.T@H@tie,-tie.T@f)
    upper_z=np.zeros(48);upper_z[26:36:3]=1.
    normal_row=upper_z@K@modes
    normal_base=upper_z@K@imposed
    normal=normal_row@stick+normal_base
    tol=1e-8*max(abs(normal),1e-12)
    if normal<=0:raise ValueError("界面未受压，当前基准模型不适用")
    q=stick
    regime="黏着"
    if abs((H@stick+f)[1])>contact["static"]*normal+tol:
        free=np.linalg.solve(H,-f)
        direction=np.sign(free[1]-free[0])
        A=np.vstack((H[0]+H[1],H[2],H[1]+direction*contact["dynamic"]*normal_row))
        rhs=-np.array([f[0]+f[1],f[2],f[1]+direction*contact["dynamic"]*normal_base])
        q=np.linalg.solve(A,rhs)
        regime="滑移"
        if direction*(q[1]-q[0])<0:raise ArithmeticError("接触滑移方向复核失败")
    u=imposed+modes@q
    force=(K@u).reshape(16,3)
    normal=float(force[8:12,2].sum())
    support=float(force[:4,2].sum())
    load=-float(force[12:,2].sum())
    if normal<=0 or not np.allclose([support,normal],load,rtol=2e-7,atol=1e-10):
        raise ArithmeticError("支反力与接触力未通过平衡复核")
    return dict(displacement_mm=displacement,load_n=load,support_n=support,contact_n=normal,
                pressure_mpa=normal/100,regime=regime,nodal_displacements_mm=u.reshape(16,3).tolist())


def run(folder):
    from tools import compression_workbench as w
    raw=(folder/"compression.k").read_bytes()
    values=w.parse(raw)
    if raw!=w.render(values):raise ValueError("本地求解器仅支持工作台的双试块基准网格和加载方式")
    out=calculate(values["materials"],values["contact"],np.asarray(w.mesh(),float),.01)
    # Proportional loading: the linear solution scales with end displacement.
    # During the hold the static solution is constant.
    out.update(engine="local_hex8",deck_sha256=w.digest(raw),history=[
        [i*.0005,min(i/10,1)*.01,min(i/10,1)*out["load_n"]] for i in range(21)])
    with (folder/"force-displacement.csv").open("w",newline="") as f:
        writer=csv.writer(f);writer.writerow(["prescribed_time_s","compression_mm","load_N"]);writer.writerows(out["history"])
    temp=folder/"result.tmp"
    temp.write_text(json.dumps(out,ensure_ascii=False,allow_nan=False),encoding="utf8")
    temp.replace(folder/"result.json")
    print("LOCAL_STATIC_COMPLETED",flush=True)


if __name__=="__main__":
    import sys
    run(Path(sys.argv[1]))
