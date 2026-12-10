"""Build bounded, actual LS-DYNA surface data for the browser WebGL viewer."""
from array import array
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import threading

import numpy as np

LOCK = threading.Lock()
HEX = np.array([[0,3,2,1],[4,5,6,7],[0,1,5,4],[1,2,6,5],[2,3,7,6],[3,0,4,7]], dtype=np.int32)
TET = np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]], dtype=np.int32)
MAX_STATES = 30


def von_mises(tensor):
    xx,yy,zz,xy,yz,zx=(tensor[...,i] for i in range(6))
    return np.sqrt(np.maximum(0,.5*((xx-yy)**2+(yy-zz)**2+(zz-xx)**2)+3*(xy**2+yz**2+zx**2)))


def _faces(connectivity, parts):
    triangles, element_indices, part_values = [], [], []
    for part in np.unique(parts):
        indices = np.flatnonzero(parts == part)
        conn = connectivity[indices]
        tet = (conn[:, 4:] == conn[:, 3:4]).all(axis=1)
        unique_count = np.diff(np.sort(conn, axis=1), axis=1)
        if np.any((np.count_nonzero(unique_count, axis=1) + 1 != 8) & ~tet):
            raise ValueError('当前三维预览仅支持四节点四面体及八节点六面体，模型包含其他实体类型。')
        if np.any(tet & (np.count_nonzero(unique_count,axis=1)+1!=4)):
            raise ValueError('存在退化四面体，不能可靠生成三维表面。')
        if np.any(tet) and np.any(~tet):
            raise ValueError('单个部件混合四面体和六面体，当前网页预览无法可靠去除内部面。')
        for is_tet, template in ((False, HEX), (True, TET)):
            elems = indices[tet == is_tet]
            if not len(elems):
                continue
            faces = connectivity[elems][:, template].reshape(-1, template.shape[1])
            keys = np.sort(faces, axis=1)
            _, first, counts = np.unique(keys, axis=0, return_index=True, return_counts=True)
            select = first[counts == 1]
            surface = faces[select]
            owners = np.repeat(elems, len(template))[select]
            if surface.shape[1] == 4:
                surface = np.concatenate((surface[:, [0,1,2]], surface[:, [0,2,3]]))
                owners = np.concatenate((owners, owners))
            triangles.append(surface.astype(np.uint32, copy=False))
            element_indices.append(owners.astype(np.uint32, copy=False))
            part_values.append(np.full(len(surface), int(part), dtype=np.int32))
    if not triangles:
        raise ValueError('没有可显示的实体单元表面。')
    return np.concatenate(triangles), np.concatenate(element_indices), np.concatenate(part_values)


def _write(path, meta, arrays):
    header = json.dumps(meta, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        pending = Path(f.name)
        f.write(b'WB3D0001'); f.write(struct.pack('<I', len(header))); f.write(header)
        for data in arrays:
            f.write(np.ascontiguousarray(data).tobytes())
    os.replace(pending, path)


def model_bundle(deck, output, expected_sha):
    """Read basic K nodes and solid connectivity without constructing Python mesh objects."""
    deck, output=Path(deck),Path(output)
    with LOCK:
        digest=hashlib.sha256()
        with deck.open('rb') as src:
            for chunk in iter(lambda:src.read(1024*1024),b''):digest.update(chunk)
        if digest.hexdigest()!=expected_sha:raise ValueError('模型快照与任务记录不一致。')
        if output.is_file() and output.stat().st_size>64:return output
        ids=array('i'); xyz=array('f'); parts=array('i'); conn=array('i')
        mode='';pending=None;long_id=False
        with deck.open(encoding='utf-8') as f:
            for line in f:
                t=line.strip()
                if not t or t.startswith('$'):continue
                if t.startswith('*'):
                    key=t.split()[0].split(',')[0].upper()
                    if pending is not None:raise ValueError('实体单元缺少节点连接行。')
                    if key.startswith('*KEYWORD') and 'LONG' in t.upper():long_id=True
                    if key.startswith('*INCLUDE'):raise ValueError('模型仍有未展开的 INCLUDE，无法建立网页预览。')
                    if key.startswith(('*ELEMENT_SHELL','*ELEMENT_BEAM','*ELEMENT_TSHELL')):
                        raise ValueError('模型含壳、梁或厚壳单元，当前网页三维预览暂不支持。')
                    if key.startswith('*ELEMENT_SOLID') and key!='*ELEMENT_SOLID':
                        raise ValueError('模型包含暂不支持的实体关键字变体。')
                    mode=key if key in ('*NODE','*ELEMENT_SOLID') else ''
                    continue
                if not mode:continue
                raw=line.split('$',1)[0].rstrip('\r\n'); width=10 if long_id else 8
                if mode=='*NODE':
                    fields=[v.strip() for v in raw.split(',')] if ',' in raw else [raw[:width],raw[width:width+16],raw[width+16:width+32],raw[width+32:width+48]]
                    if len(fields)<4:raise ValueError('节点数据不完整。')
                    ids.append(int(fields[0])); xyz.extend(float(v.replace('D','E').replace('d','e')) for v in fields[1:4])
                else:
                    fields=[v.strip() for v in raw.split(',')] if ',' in raw else [raw[i:i+width].strip() for i in range(0,len(raw),width)]
                    while fields and not fields[-1]:fields.pop()
                    if pending is None and len(fields)==2:
                        pending=(int(fields[0]),int(fields[1]));continue
                    if pending is not None:
                        if len(fields) not in (8,10):raise ValueError('双行实体连接字段格式不受支持。')
                        if len(fields)==10 and any(int(v or 0) for v in fields[8:]):raise ValueError('高阶实体暂不支持网页三维预览。')
                        eid,pid=pending;nodes=fields[:8];pending=None
                    else:
                        if len(fields)<10:raise ValueError('实体单元字段不足。')
                        eid,pid=int(fields[0]),int(fields[1]);nodes=fields[2:10]
                    parts.append(pid);conn.extend(int(n) for n in nodes)
        if pending is not None or not ids or not parts:raise ValueError('模型节点或实体单元不完整。')
        node_ids=np.asarray(ids,dtype=np.int32);coords=np.asarray(xyz,dtype=np.float32).reshape(-1,3)
        node_ids_order=np.argsort(node_ids); sorted_ids=node_ids[node_ids_order]
        ids_in_conn=np.asarray(conn,dtype=np.int32).reshape(-1,8)
        positions=np.searchsorted(sorted_ids,ids_in_conn)
        if np.any(positions>=len(sorted_ids)) or np.any(sorted_ids[np.minimum(positions,len(sorted_ids)-1)]!=ids_in_conn):
            raise ValueError('单元引用了不存在的节点，不能生成三维模型。')
        connectivity=node_ids_order[positions].astype(np.int32)
        tri, owners, pids=_faces(connectivity,np.asarray(parts,dtype=np.int32))
        used, remap=np.unique(tri,return_inverse=True);tri=remap.reshape(-1,3).astype('<u4')
        base=np.asarray(coords[used],dtype='<f4');pids=np.asarray(pids,dtype='<i4')
        meta={'version':1,'nodes':len(base),'triangles':len(tri),'frames':1,'times':[0.0],
              'stress':False,'stressUnit':'','source':'keyword','stressMethod':''}
        output.parent.mkdir(parents=True,exist_ok=True);_write(output,meta,[base,tri,pids,base.reshape(1,-1,3)])
        return output


def result_bundle(d3plot, output, stress_unit, length_unit):
    """Convert actual output coordinates and solid stresses, preserving IDs and times."""
    try:
        from lasso.dyna import D3plot, ArrayType
    except ImportError as exc:
        raise ValueError('缺少 d3plot 读取组件，暂不能在网页显示云图。') from exc
    d3plot, output = Path(d3plot), Path(output)
    with LOCK:
        if output.is_file() and output.stat().st_size > 64:
            return output
        index = D3plot(str(d3plot), state_array_filter=[ArrayType.global_timesteps], buffered_reading=True)
        total_states=index.n_timesteps
        if total_states<1:raise ValueError('d3plot 不含可用时间帧。')
        selected=set(np.unique(np.linspace(0,total_states-1,min(MAX_STATES,total_states),dtype=int)).tolist())
        del index
        raw = D3plot(str(d3plot), state_array_filter=[ArrayType.node_displacement,
                     ArrayType.element_solid_stress, ArrayType.global_timesteps,
                     ArrayType.element_solid_is_alive], state_filter=selected, buffered_reading=True)
        a = raw.arrays
        for unsupported in ('element_shell_node_indexes','element_beam_node_indexes','element_tshell_node_indexes'):
            if len(a.get(unsupported, [])):
                raise ValueError('该结果包含壳、梁或厚壳单元；网页三维结果暂不支持此组合，请用 LS-PrePost 查看。')
        conn=a.get('element_solid_node_indexes'); pindex=a.get('element_solid_part_indexes')
        coords=a.get('node_coordinates'); positions=a.get('node_displacement')
        if conn is None or pindex is None or coords is None or positions is None or not len(positions):
            raise ValueError('d3plot 缺少实体网格或节点位置，不能显示动画。')
        if conn.ndim != 2 or conn.shape[1] != 8:
            raise ValueError('实体单元格式暂不支持网页三维结果。')
        tri, owners, part_index = _faces(conn, pindex)
        used, remap = np.unique(tri, return_inverse=True)
        tri = remap.reshape(-1,3).astype('<u4')
        base = np.asarray(coords[used], dtype='<f4')
        # LS-DYNA d3plot records deformed node coordinates in node_displacement.
        states = np.arange(len(positions))
        frames = np.asarray(positions[states][:,used,:], dtype='<f4')
        times_all=a.get('timesteps')
        times=[float(times_all[i]) for i in states] if times_all is not None else []
        stress=a.get('element_solid_stress'); vm=None
        if stress is not None and stress.ndim == 4 and stress.shape[-1] >= 6:
            vals=np.asarray(stress[states][:,owners,:,:6],dtype=np.float64).mean(axis=2)
            vm=np.asarray(von_mises(vals),dtype='<f4')
        alive=a.get('element_solid_is_alive')
        if alive is not None and np.any(alive[states][:,owners] <= 0):
            raise ValueError('结果含删除单元，网页动画尚不能正确隐藏失效单元，请使用 LS-PrePost。')
        ids=a.get('part_ids'); part_ids=np.asarray(ids[part_index] if ids is not None else part_index,dtype='<i4')
        meta={'version':1,'nodes':len(base),'triangles':len(tri),'frames':len(states),
              'times':times,'totalFrames':total_states,'stress':vm is not None,'stressUnit':stress_unit or '原模型应力单位',
              'lengthUnit':length_unit or '原模型长度单位',
              'source':'d3plot','stressMethod':'实体积分点平均后计算 von Mises，按单元分色'}
        arrays=[base,tri,part_ids,frames]
        if vm is not None:arrays.append(vm)
        output.parent.mkdir(parents=True,exist_ok=True);_write(output,meta,arrays)
        return output
