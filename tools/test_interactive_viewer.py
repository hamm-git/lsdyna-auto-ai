import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from tools import interactive_viewer as v


class SurfaceTests(unittest.TestCase):
    def test_shared_hex_face_removed_and_parts_remain_distinct(self):
        cells=np.array([[0,1,2,3,4,5,6,7],[1,8,9,2,5,10,11,6]],dtype=np.int32)
        tri,owners,parts=v._faces(cells,np.array([11,11]))
        self.assertEqual(len(tri),20)
        self.assertEqual(set(owners),{0,1})
        separate,_,_=v._faces(cells,np.array([11,12]))
        self.assertEqual(len(separate),24)

    def test_two_tetrahedra_remove_shared_face(self):
        cells=np.array([[0,1,2,3,3,3,3,3],[0,2,1,4,4,4,4,4]],dtype=np.int32)
        tri,owners,_=v._faces(cells,np.array([1,1]))
        self.assertEqual(len(tri),6)
        self.assertEqual(set(owners),{0,1})

    def test_von_mises_known_stress_states(self):
        tensors=np.array([[100.,0,0,0,0,0],[10,10,10,0,0,0],[0,0,0,20,0,0]])
        np.testing.assert_allclose(v.von_mises(tensors),[100,0,20*np.sqrt(3)])

    def test_model_bundle_uses_source_hash_and_coordinates(self):
        text='*KEYWORD\n*NODE\n1,0,0,0\n2,1,0,0\n3,1,1,0\n4,0,1,0\n5,0,0,1\n6,1,0,1\n7,1,1,1\n8,0,1,1\n*ELEMENT_SOLID\n1,7\n1,2,3,4,5,6,7,8,0,0\n*END\n'
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);source=p/'model.k';source.write_text(text,encoding='utf-8');sha=hashlib.sha256(source.read_bytes()).hexdigest()
            out=v.model_bundle(source,p/'model.bin',sha);raw=out.read_bytes();n=struct.unpack('<I',raw[8:12])[0];meta=json.loads(raw[12:12+n])
            self.assertEqual((meta['nodes'],meta['triangles'],meta['frames']),(8,12,1))
            self.assertEqual(meta['source'],'keyword')
            source.write_text(text+'$ changed\n',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'不一致'):v.model_bundle(source,out,sha)

    def test_result_limits_states_before_loading_and_keeps_endpoints(self):
        calls=[]
        class FakeD3:
            def __init__(self,filename,**kw):
                calls.append(kw);self.n_timesteps=41
                indices=sorted(kw.get('state_filter') or range(41))
                self.arrays={'node_coordinates':np.array([[0,0,0],[1,0,0],[0,1,0],[0,0,1]],dtype=np.float32),
                    'element_solid_node_indexes':np.array([[0,1,2,3,3,3,3,3]],dtype=np.int32),
                    'element_solid_part_indexes':np.array([0]),'part_ids':np.array([19]),
                    'node_displacement':np.zeros((len(indices),4,3),dtype=np.float32),
                    'timesteps':np.array(indices,dtype=np.float32),
                    'element_solid_stress':np.zeros((len(indices),1,1,6),dtype=np.float32),
                    'element_solid_is_alive':np.ones((len(indices),1),dtype=np.float32)}
        with tempfile.TemporaryDirectory() as d, patch('lasso.dyna.D3plot',FakeD3):
            p=v.result_bundle(Path(d)/'d3plot',Path(d)/'out.bin','Pa','m')
            raw=p.read_bytes();n=struct.unpack('<I',raw[8:12])[0];meta=json.loads(raw[12:12+n])
            self.assertEqual((meta['frames'],meta['totalFrames']),(30,41))
            self.assertEqual((meta['times'][0],meta['times'][-1]),(0,40))
            self.assertEqual((meta['lengthUnit'],meta['stressUnit']),('m','Pa'))
            self.assertEqual(len(calls[1]['state_filter']),30)


if __name__=='__main__':unittest.main()
