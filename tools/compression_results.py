"""Read real compression outputs, preserve provenance, and screen result quality."""
from datetime import datetime, timezone
import csv
from html import escape
import json
from pathlib import Path
import re
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
VERSION = 2


def _series(time, values):
    """Sort, deduplicate and reject nonfinite samples rather than fabricate data."""
    times = np.asarray(time, dtype=float).reshape(-1)
    data = np.asarray(values, dtype=float).reshape(-1)
    if len(times) != len(data):
        raise ValueError("时间与结果点数不一致")
    if not np.isfinite(times).all() or not np.isfinite(data).all():
        raise ValueError("结果中存在非有限数值，需核对原始输出")
    return sorted(dict(zip(times.tolist(), data.tolist())).items())


def _column(data, rows, columns, index):
    array = np.asarray(data, dtype=float)
    if array.size != rows * columns:
        raise ValueError("结果维度与时间、对象编号不一致")
    return array.reshape(rows, columns)[:, index]


def _ascii(run, settings):
    number = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[EeDd][-+]?\d+)?"
    as_number = lambda text: float(text.replace('D','E').replace('d','e'))
    displacement=[]; time=[]; force=[]
    node=settings['node']; axis='xyz'.index(settings['axis'])
    nodout=run/'nodout'; current_time=None
    if node is not None and nodout.is_file():
        for line in nodout.read_text(errors='replace').splitlines():
            header=re.search(r'at\s+time\s+('+number+r')',line,re.I)
            if header: current_time=as_number(header.group(1)); continue
            match=re.match(r'^\s*(\d+)\s+(.*)$',line)
            if match and current_time is not None and int(match.group(1))==node:
                values=re.findall(number,match.group(2))
                if len(values)>=3: displacement.append((current_time,as_number(values[axis])))
    rcforc=run/'rcforc'
    if settings['contact'] is not None and rcforc.is_file():
        pattern=re.compile(r'slave\s+(\d+)\s+time\s+('+number+r')\s+x\s+('+number+r')\s+y\s+('+number+r')\s+z\s+('+number+r')',re.I)
        for line in rcforc.read_text(errors='replace').splitlines():
            match=pattern.search(line)
            if match and int(match.group(1))==settings['contact']:
                time.append(as_number(match.group(2)))
                force.append(sum(as_number(match.group(i))**2 for i in (3,4,5))**.5)
    energy={key:[] for key in ('time','kinetic','internal','hourglass','total')}
    glstat=run/'glstat'
    if glstat.is_file():
        labels={'time':'time','kinetic energy':'kinetic','internal energy':'internal','hourglass energy':'hourglass','total energy':'total'}
        for line in glstat.read_text(errors='replace').splitlines():
            text=line.strip().lower()
            for label,key in labels.items():
                if text.startswith(label):
                    match=re.match(number,text[len(label):].lstrip('. ='))
                    if match:energy[key].append(as_number(match.group()))
                    break
    sources = {}
    for key, filename, present in [("displacement", "nodout", displacement),
                                   ("contact_force", "rcforc", time),
                                   ("energy", "glstat", energy["time"])]:
        if present:
            sources[key] = filename
    return displacement, list(zip(time, force)), energy, sources, []


def _binout(run, displacement, force, energy, sources, notes, settings):
    files = sorted(run.glob("binout*"))
    if not files:
        return displacement, force, energy
    try:
        from lasso.dyna import Binout
    except ImportError:
        notes.append("存在 binout，但当前运行环境缺少 lasso-python，二进制结果未读取。")
        return displacement, force, energy
    reader = Binout(str(run / "binout*"))
    origin = ", ".join(p.name for p in files)
    groups = reader.read()
    try:
        if settings['node'] is not None and not displacement and "nodout" in groups:
            try:
                ids = np.asarray(reader.read("nodout", "ids")).reshape(-1)
                matches = np.flatnonzero(ids == settings['node'])
                if len(matches) != 1:
                    raise ValueError(f"未找到唯一的监测节点 {settings['node']}")
                time = np.asarray(reader.read("nodout", "time")).reshape(-1)
                values = _column(reader.read("nodout", settings['axis']+"_displacement"), len(time), len(ids), int(matches[0]))
                displacement = _series(time, values)
                sources["displacement"] = origin + f": nodout / node {settings['node']} / {settings['axis']}_displacement"
            except (ValueError, KeyError, IndexError) as exc:
                notes.append("节点位移读取失败：" + str(exc))
        if settings['contact'] is not None and not force and "rcforc" in groups:
            try:
                ids = np.asarray(reader.read("rcforc", "ids")).reshape(-1)
                sides = np.asarray(reader.read("rcforc", "side")).reshape(-1)
                matches = np.flatnonzero((ids == settings['contact']) & (sides == 0))
                if len(matches) != 1:
                    raise ValueError("未找到唯一的接触界面 1 从面；不合并主从面力")
                time = np.asarray(reader.read("rcforc", "time")).reshape(-1)
                xyz = [_column(reader.read("rcforc", axis + "_force"), len(time), len(ids), int(matches[0])) for axis in "xyz"]
                force = _series(time, np.sqrt(sum(v * v for v in xyz)))
                sources["contact_force"] = origin + f": rcforc / interface {settings['contact']} / slave resultant magnitude"
            except (ValueError, KeyError, IndexError) as exc:
                notes.append("接触力读取失败：" + str(exc))
        if not energy["time"] and "glstat" in groups:
            try:
                time = np.asarray(reader.read("glstat", "time")).reshape(-1)
                energy = {"time": time.tolist()}
                available = reader.read("glstat")
                for key in ("kinetic", "internal", "hourglass", "total", "external_work"):
                    name = key if key == "external_work" else key + "_energy"
                    energy[key] = np.asarray(reader.read("glstat", name)).reshape(-1).tolist() if name in available else []
                sources["energy"] = origin + ": glstat"
            except (ValueError, KeyError, IndexError) as exc:
                notes.append("能量读取失败：" + str(exc))
    finally:
        # The installed LASSO wrapper owns LSTC LSDA file handles.
        close = getattr(reader.lsda, "close", None)
        if close:
            close()
    return displacement, force, energy


def pair_series(displacement, force):
    displacement = _series(*zip(*displacement)) if displacement else []
    force = _series(*zip(*force)) if force else []
    if len(displacement) < 2 or len(force) < 2:
        return []
    x, y = zip(*displacement)
    # Single-precision binout branches can differ by a fraction of a time step.
    # Clamp only roundoff at the boundary, never extrapolate a missing interval.
    tolerance = max(1e-10, max(abs(x[0]), abs(x[-1])) * 1e-7)
    return [[t, -float(np.interp(min(max(t, x[0]), x[-1]), x, y)), f]
            for t, f in force if x[0] - tolerance <= t <= x[-1] + tolerance]


def assess(curves):
    pairs = curves["force_displacement"]
    energy = curves["energy"]
    checks = [{"code": "unvalidated", "level": "info", "message": "模型的网格、加载时间及参考解仍需工程验证；正常终止不代表结果已经验证。"}]
    metrics = {"samples": len(pairs), "final_compression_mm": pairs[-1][1] if pairs else None,
               "peak_contact_force_N": max((p[2] for p in pairs), default=None),
               "final_contact_force_N": pairs[-1][2] if pairs else None,
               "final_kinetic_internal_ratio": None, "final_kinetic_energy_Nmm": None,
               "final_internal_energy_Nmm": None}
    settings=curves.get('settings',{'node':13,'target':.01,'quasistatic':True})
    if len(pairs) < 2 and settings.get('node') is not None:
        checks.append({"code": "missing_curve", "level": "warning", "message": "位移或接触力数据不足，不能形成力—位移曲线。"})
    elif pairs and settings.get('target') is not None and abs(pairs[-1][1]-settings['target'])>max(abs(settings['target'])*.05,1e-8):
        checks.append({"code": "displacement", "level": "warning", "message": f"最终监测位移与当前模型的 {settings['target']:g} mm 目标不一致，需复核加载与输出时间。"})
    kinetic, internal = energy.get("kinetic", []), energy.get("internal", [])
    if kinetic and internal and len(kinetic) == len(internal) == len(energy.get("time", [])):
        ke, ie = float(kinetic[-1]), float(internal[-1])
        if not np.isfinite([ke, ie]).all():
            raise ValueError("能量输出中存在非有限数值")
        metrics.update(final_kinetic_energy_Nmm=ke, final_internal_energy_Nmm=ie)
        if ie > 1e-15:
            ratio = abs(ke) / ie
            metrics["final_kinetic_internal_ratio"] = ratio
            if settings.get('quasistatic') and ratio > .1:
                checks.append({"code": "dynamic_energy", "level": "warning", "message": "末帧动能相对内能偏高，未通过本项目 10% 的初步筛查阈值；准静态解释需复核加载、接触、约束和能量历程。此阈值不构成验证标准。"})
        else:
            checks.append({"code": "internal_energy", "level": "warning", "message": "末帧内能接近零或非正，不能判定准静态响应。"})
    else:
        checks.append({"code": "missing_energy", "level": "warning", "message": "能量历程不完整，无法进行初步准静态检查。"})
    for note in curves.get("read_warnings", []):
        checks.append({"code": "reader", "level": "warning", "message": note})
    quality = {"status": "review_required" if any(c["level"] == "warning" for c in checks) else "not_validated",
               "title": "需要复核" if any(c["level"] == "warning" for c in checks) else "已提取，尚待工程验证",
               "checks": checks, "kinetic_ratio_screening_limit": .1,
               "reference": "https://lsdyna.ansys.com/quasistatic-simulation/"}
    return metrics, quality


def read_results(run, settings=None):
    run = Path(run)
    settings={'node':13,'contact':1,'axis':'z','target':.01,'template':'compression','quasistatic':True,**(settings or {})}
    displacement, force, energy, sources, notes = _ascii(run,settings)
    displacement, force, energy = _binout(run, displacement, force, energy, sources, notes,settings)
    conversion='原文件与显示均采用 mm、N、s、N·mm。'
    if settings.get('unitSystem')=='m-kg-s':
        # Keep the existing display/export contract (mm, N, N·mm) explicit.
        displacement=[(t,value*1000.0) for t,value in displacement]
        energy={key:(values if key=='time' else [v*1000.0 for v in values]) for key,values in energy.items()}
        conversion='原文件采用 m、kg、s：位移从 m 换算为 mm，能量从 J 换算为 N·mm；时间和力保持 s、N。'
    curves = {"extraction_version": VERSION, "node": settings['node'], "settings":settings,"displacement": displacement,
              "contact_force": force, "energy": energy, "force_displacement": pair_series(displacement, force),
              "units": {"time": "s", "displacement": "mm", "force": "N", "energy": "N mm"},
              "force_definition": f"rcforc interface {settings['contact']} slave resultant magnitude",
              "pairing": "linear interpolation in shared time range; roundoff-only boundary clamping",
              "sources": sources, "read_warnings": notes,'unit_conversion':conversion}
    curves["metrics"], curves["quality"] = assess(curves)
    return curves


def _chart(series, ylabel, xlabel):
    series = [s for s in series if s["points"]]
    if not series:
        return '<p>没有可用数据。</p>'
    points = [p for s in series for p in s["points"]]
    xs, ys = zip(*points)
    xmin, xmax = min(0, min(xs)), max(xs)
    ymin, ymax = min(0, min(ys)), max(ys)
    dx, dy = xmax - xmin or 1, ymax - ymin or 1
    lines = []
    colors = ["#126b5f", "#b76624", "#527ba2"]
    for s, color in zip(series, colors):
        path = ' '.join(f'{60 + (x-xmin)/dx*660:.3f},{260 - (y-ymin)/dy*220:.3f}' for x, y in s["points"])
        lines.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2"/><text x="{65+len(lines)*220}" y="20" fill="{color}">{escape(s["name"])}</text>')
    ticks = ''.join(f'<text x="{60+i*165}" y="280" text-anchor="middle">{xmin+dx*i/4:.4g}</text><text x="52" y="{264-i*55}" text-anchor="end">{ymin+dy*i/4:.4g}</text>' for i in range(5))
    return f'<svg viewBox="0 0 780 315" role="img" aria-label="{escape(ylabel)}"><path d="M60 40V260H720" fill="none" stroke="#84949c"/>{ticks}{"".join(lines)}<text x="10" y="36">{escape(ylabel)}</text><text x="720" y="305" text-anchor="end">{escape(xlabel)}</text></svg>'


def report_html(curves, run):
    metrics, quality = curves["metrics"], curves["quality"]
    settings=curves.get('settings',{'template':'compression','node':13,'axis':'z'})
    imported=settings.get('template')=='imported'
    title='模型分析报告' if imported else '试块压缩分析报告'
    scope='导入模型的单位由使用者确认，完整材料本构、接触、约束与网格质量仍需工程核查。' if imported else '当前双单元模板用于工作流调试，尚不能作为工程预测模型。'
    if settings.get('template')=='parametric_compression':scope='参数化线弹性压缩模型采用上下端面横向约束及位移或力加载；需要网格、加载时间和参考解验证后才能用于定量预测。'
    def val(value):
        return "无可用数据" if value is None else f"{value:.6g}"
    rows = [("曲线点数", str(metrics["samples"])), ("最终压缩位移 / mm", val(metrics["final_compression_mm"])),
            ("峰值接触合力 / N", val(metrics["peak_contact_force_N"])), ("最终接触合力 / N", val(metrics["final_contact_force_N"])),
            ("末帧动能 / N mm", val(metrics["final_kinetic_energy_Nmm"])), ("末帧内能 / N mm", val(metrics["final_internal_energy_Nmm"])),
            ("末帧动能 / 内能", val(metrics["final_kinetic_internal_ratio"]))]
    table = ''.join(f'<tr><th>{escape(k)}</th><td>{escape(v)}</td></tr>' for k, v in rows)
    checks = ''.join(f'<li>{escape(c["message"])}</li>' for c in quality["checks"])
    pairs = curves["force_displacement"]
    curve = _chart([{"name": "从面接触合力", "points": [(p[1], p[2]) for p in pairs]}], "接触合力 / N", "压缩位移 / mm")
    energy = curves["energy"]
    energy_plot = _chart([{"name": label, "points": list(zip(energy.get("time", []), energy.get(key, [])))}
                          for key, label in [("kinetic", "动能"), ("internal", "内能")]], "能量 / N mm", "时间 / s")
    sources = ''.join(f'<li>{escape(k)}：{escape(v)}</li>' for k, v in curves["sources"].items())
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>{title}</title><style>body{{max-width:960px;margin:40px auto;padding:0 24px;font:15px/1.7 'Microsoft YaHei',sans-serif;color:#203b49}}h1,h2{{line-height:1.4}}table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;border-bottom:1px solid #dde5e8;padding:9px}}svg{{width:100%;font-size:12px}}.notice{{background:#fff6e6;padding:14px;border-left:4px solid #b76624}}small{{color:#657885}}@media print{{body{{margin:0}}svg{{break-inside:avoid}}}}</style>
<h1>{title}</h1><p class="notice">{escape(quality["title"])}。曲线来自实际 LS-DYNA 输出；本报告不将正常终止等同于工程验证通过。</p>
<small>运行记录：{escape(str(run))}<br>报告生成时间：{datetime.now(timezone.utc).isoformat()}<br>提取版本：{VERSION}</small>
<h2>主要指标</h2><table>{table}</table><h2>力—位移曲线</h2>{curve}<p>监测节点 {settings.get('node')} 的 {escape(settings.get('axis','z').upper())} 向位移取负；力为接触界面 {settings.get('contact',1)} 从面的三向合力大小，不是单独轴向反力。只在公共时间区间插值配对。</p>
<h2>能量历程</h2>{energy_plot}<h2>检查与使用范围</h2><ul>{checks}</ul><p>{scope}</p><p>{escape(curves.get('unit_conversion',''))}</p>
<p>准静态检查依据：<a href="https://lsdyna.ansys.com/quasistatic-simulation/">LS-DYNA 官方说明</a>要求动能相对内能保持较小；本项目 10% 仅为初步筛查设置。</p><h2>数据来源</h2><ul>{sources}</ul></html>'''


def _write(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(raw)
    Path(stream.name).replace(path)


def extract(run,settings=None):
    run = Path(run)
    curves = read_results(run,settings)
    # All derived files are replaceable. Raw solver files are never changed.
    report = report_html(curves, run).encode("utf-8")
    raw = json.dumps(curves, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    with tempfile.NamedTemporaryFile("w", dir=run, newline="", encoding="utf-8-sig", delete=False) as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_s", "compression_mm", "contact_resultant_N"])
        writer.writerows(curves["force_displacement"])
    Path(stream.name).replace(run / "force-displacement.csv")
    _write(run / "report.html", report)
    _write(run / "curves.json", raw)
    return curves
