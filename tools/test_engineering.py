from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from tools import compression_model as model
from tools import compression_workbench as solver
from tools import keyword_deck as deck
from tools import batch_tasks as batch
from tools import gpt_settings


class ParametricModelTests(unittest.TestCase):
    def data(self):
        return {**deepcopy(solver.DEFAULT),'model':deepcopy(model.DEFAULT)}

    def test_legacy_deck_stays_legacy(self):
        raw=solver.render(solver.DEFAULT)
        self.assertNotIn(model.MARKER.encode(),raw)
        self.assertEqual(solver.render(solver.parse(raw)),raw)

    def test_parametric_roundtrip_and_references(self):
        data=self.data();data['model'].update(width=12,depth=8,lowerHeight=7,upperHeight=9,divisions=3)
        raw=solver.render(data)
        self.assertEqual(solver.render(solver.parse(raw)),raw)
        report=deck.inspect(raw.decode())
        self.assertFalse(report['errors'])
        self.assertEqual(report['counts']['solids'],54)
        self.assertEqual(report['counts']['nodes'],128)
        self.assertEqual(np.max(np.asarray(report['mesh']['nodes']),axis=0).tolist(),[12,8,16])

    def test_interface_normals_face_each_other(self):
        g=model.geometry(model.DEFAULT);xyz=np.asarray(g['nodes'])
        for key,sign in [('lower_segments',1),('upper_segments',-1)]:
            for quad in g[key]:
                a,b,c=xyz[np.asarray(quad[:3])-1]
                self.assertGreater(sign*np.cross(b-a,c-a)[2],0)

    def test_generated_model_enables_energy_diagnostics(self):
        raw=solver.render(self.data()).decode()
        self.assertIn('*CONTROL_ENERGY\n2,2,2,2\n',raw)
        self.assertIn('*DATABASE_MATSUM\n',raw)
        self.assertEqual(solver.render(solver.parse(raw.encode())),raw.encode())

    def test_force_is_distributed_as_total_force(self):
        data=self.data();data['model'].update(loadMode='force',force=1234)
        raw=solver.render(data).decode();lines=raw.splitlines();i=lines.index('*LOAD_NODE_SET')
        per_node=float(lines[i+1].split(',')[3])
        self.assertAlmostEqual(-per_node*len(model.geometry(data['model'])['top']),1234,places=8)
        self.assertNotIn('*BOUNDARY_PRESCRIBED_MOTION_SET',raw)
        self.assertIsNone(model.post(data['model'])['target'])

    def test_loading_plateau_extends_beyond_termination_for_both_load_modes(self):
        for mode in ('displacement','force'):
            data=self.data();data['model']['loadMode']=mode
            text=solver.render(data).decode();lines,cards=deck.blocks(text)
            curve=next(c for c in cards if c['key']=='*DEFINE_CURVE')
            points=[tuple(map(float,deck.fields(lines[r]))) for r in curve['data'][1:]]
            end=data['model']['duration'];value=-data['model']['compression'] if mode=='displacement' else 1
            self.assertGreater(points[-1][0],end)
            self.assertEqual(points[-2],(end,value));self.assertEqual(points[-1],(end*2,value))
            self.assertEqual(solver.render(solver.parse(text.encode())),text.encode())

    def test_monitor_follows_the_new_mesh(self):
        p=model.post(model.DEFAULT);g=model.geometry(model.DEFAULT)
        self.assertIn(p['node'],g['top'])
        self.assertNotEqual(p['node'],13)

    def test_invalid_model_does_not_render(self):
        for key,value in [('divisions',20),('width',float('inf')),('duration',0)]:
            data=self.data();data['model'][key]=value
            with self.assertRaises(ValueError):solver.render(data)


class KeywordTests(unittest.TestCase):
    def setUp(self):self.text=solver.render(solver.DEFAULT).decode()

    def test_no_edit_preserves_every_character(self):
        original=self.text.replace('*SECTION_SOLID','$ unknown comment\r\n*SECTION_SOLID')
        self.assertEqual(deck.edit(original,[])['text'],original)

    def test_focused_material_edit_preserves_other_lines_and_fields(self):
        report=deck.inspect(self.text);card=report['materials'][0]
        changed=deck.edit(self.text,[{**card,'young':180000}])
        before=self.text.splitlines();after=changed['text'].splitlines()
        self.assertEqual(sum(a!=b for a,b in zip(before,after)),1)
        line=next(line for line in after if line.startswith('1,7.85e-09,'))
        self.assertEqual(line,'1,7.85e-09,180000,0.3')
        self.assertEqual(changed['materials'][1]['young'],70000)

    def test_fixed_field_edit_does_not_reformat_untouched_density(self):
        fixed=''.join(v.rjust(10) for v in ['1','7.8532E-9','210000','.30'])
        source=self.text.replace('1,7.85e-09,210000,0.3',fixed)
        card=deck.inspect(source)['materials'][0]
        result=deck.edit(source,[{**card,'young':180000}])['text']
        updated=next(line for line in result.splitlines() if '7.8532E-9' in line)
        self.assertEqual(updated[:20],fixed[:20]);self.assertEqual(updated[30:],fixed[30:])

    def test_change_plan_matches_actual_fields_lines_and_crlf_hashes(self):
        from hashlib import sha256
        source=self.text.replace('\n','\r\n');card=deck.inspect(source,False)['materials'][0]
        result=deck.edit(source,[{**card,'young':180000.123456789}],False);plan=result['plan']
        self.assertEqual(plan['inputSha256'],sha256(source.encode()).hexdigest())
        self.assertEqual(plan['outputSha256'],sha256(result['text'].encode()).hexdigest())
        self.assertEqual(len(plan['changes']),1);change=plan['changes'][0]
        self.assertEqual((change['kind'],change['target'],change['keyword']),('material',1,'*MAT_ELASTIC'))
        actual=deck.fields(result['text'].splitlines()[change['line']-1])
        self.assertEqual(change['fields'],[{'field':'young','before':210000,'after':deck.number(actual[2])}])
        self.assertEqual(result['text'].count('\r\n'),source.count('\r\n'))
        unchanged=deck.edit(source,[],False)['plan']
        self.assertEqual(unchanged['changes'],[]);self.assertEqual(unchanged['inputSha256'],unchanged['outputSha256'])

    def test_bad_reference_blocks_submission(self):
        text=self.text.replace('2,2,9,10,11,12,13,14,15,16','2,2,999,10,11,12,13,14,15,16')
        self.assertFalse(deck.inspect(text)['ok'])

    def test_include_resolution_and_cycle_detection(self):
        files={'project/main.k':'*KEYWORD\n*INCLUDE\nsub/mesh.k\n*END\n',
               'project/sub/mesh.k':'*INCLUDE\n../part.k\n',
               'project/part.k':self.text}
        result=deck.flatten(files,'project/main.k')
        self.assertTrue(deck.inspect(result)['ok'])
        self.assertNotIn('*INCLUDE',result)
        self.assertEqual(result.count('*END'),1)
        with self.assertRaises(ValueError):deck.flatten({'a.k':'*INCLUDE\na.k\n'},'a.k')
        with self.assertRaises(ValueError):deck.flatten({'a.k':'*INCLUDE\n../../outside.k\n'},'a.k')

    def test_contact_edit_preserves_curve_and_nodes(self):
        card=deck.inspect(self.text)['contacts'][0]
        result=deck.edit(self.text,[{**card,'dynamic':.1}])['text']
        self.assertEqual(result.split('*NODE\n')[1].split('*CONTACT')[0],self.text.split('*NODE\n')[1].split('*CONTACT')[0])
        self.assertEqual(deck.inspect(result)['contacts'][0]['dynamic'],.1)

    def test_imported_batch_snapshots_and_scan_are_distinct(self):
        mat=deck.inspect(self.text)['materials'][1]
        with tempfile.TemporaryDirectory(prefix='fengzhuang-task-check-') as directory:
            with patch.object(batch,'BATCHES',Path(directory)),patch.object(solver,'solver_path',return_value=Path('installed.exe')):
                task=batch.create({'deckText':self.text,'originalText':self.text,'units':'mm-N-s-t',
                                   'scanBlock':mat['block'],'scanValues':[50000,90000],'post':{'node':13,'contact':1}})
                self.assertEqual(len(task['cases']),2)
                self.assertNotEqual(task['cases'][0]['sha256'],task['cases'][1]['sha256'])
                self.assertNotIn('deck_text',task['cases'][0])
                for case in task['cases']:
                    dest=Path(directory)/task['id']/case['id']
                    self.assertEqual((dest/'original.k').read_text(),self.text)
                    report=deck.inspect((dest/'compression.k').read_text())
                    self.assertEqual(report['materials'][1]['young'],case['parameters']['scan_young'])
                    self.assertTrue((dest/'mesh.json').exists())
                self.assertTrue(batch.case_detail(task['id'],'case-0001')['mesh']['nodes'])

    def test_import_requires_explicit_units(self):
        with self.assertRaisesRegex(ValueError,'单位'):
            with patch.object(solver,'solver_path',return_value=Path('installed.exe')):
                batch.plan_imported({'deckText':self.text})


class RealKeywordFormatsTests(unittest.TestCase):
    def test_mesh_only_file_explains_missing_model_instead_of_flooding_errors(self):
        fixture=Path('02_模型模板/Cylinder_mid_2D_1mm.k')
        if not fixture.exists():self.skipTest('mesh fixture unavailable')
        report=deck.inspect(fixture.read_text(encoding='utf-8'),False)
        self.assertFalse(report['ok'])
        self.assertEqual(report['counts']['solids'],5000)
        self.assertEqual(report['counts']['parts'],0)
        self.assertTrue(any('可能只是网格文件' in e for e in report['errors']))
        self.assertLess(len(report['errors']),5)

    def velocity(self):
        return solver.render(solver.DEFAULT).decode().replace('*END','*INITIAL_VELOCITY_GENERATION\n         2         2       0.0       0.0       0.0    -249.0         0         0\n       0.0       0.0       0.0       0.0       0.0       0.0         0         0\n*END')
    def test_velocity_multiplier_preserves_direction_identity_and_other_cards(self):
        text=self.velocity();original=deck.inspect(text,False);v=original['velocities'][0]
        result=deck.edit(text,[{**v,'scale':2}],False)
        after=result['velocities'][0];self.assertEqual((after['vx'],after['vy'],after['vz']),(0,0,-498))
        self.assertEqual(after['partId'],2);self.assertEqual(result['materials'],original['materials'])
        a=text.splitlines();b=result['text'].splitlines();changed=[(x,y) for x,y in zip(a,b) if x!=y]
        self.assertEqual(len(changed),1)
        before_fields=deck.fields(changed[0][0]);after_fields=deck.fields(changed[0][1])
        self.assertEqual([i for i,(x,y) in enumerate(zip(before_fields,after_fields)) if x!=y],[5])
    def test_velocity_multiplier_rejects_invalid_or_rotating_targets(self):
        text=self.velocity();v=deck.inspect(text,False)['velocities'][0]
        for factor in (0,-1,1001,float('nan')):
            with self.subTest(factor=factor),self.assertRaises(ValueError):deck.edit(text,[{**v,'scale':factor}],False)
        rotating=text.replace('         2         2       0.0','         2         2       1.0')
        self.assertFalse(deck.inspect(rotating,False)['velocities'][0]['editable'])
    def multiline(self):
        text=solver.render(solver.DEFAULT).decode();lines,cards=deck.blocks(text)
        solid=next(b for b in cards if b['key']=='*ELEMENT_SOLID');records=[]
        for row in solid['data']:
            values=deck.fields(lines[row],8)
            records+= [','.join(values[:2])+'\n',','.join(values[2:]+['0','0'])+'\n']
        return ''.join(lines[:solid['start']+1]+records+lines[solid['end']:])
    def johnson(self):
        text=solver.render(solver.DEFAULT).decode();lines,cards=deck.blocks(text)
        material=next(b for b in cards if b['key']=='*MAT_ELASTIC')
        block=['*MAT_JOHNSON_COOK_TITLE\n','Preserved JC material\n',
               '1,7.85e-9,80000,210000,0.3,0,0,0\n','300,400,.5,.01,1,1700,293,1\n',
               '500,0,0,0,.1,.2,.3,.4\n','.5,0,0,1e-6,0,0,0\n']
        text=''.join(lines[:material['start']]+block+lines[material['end']:])
        return text.replace('*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE\n','*CONTACT_ERODING_SURFACE_TO_SURFACE_ID\n         1BALL TO TARGET\n')
    def test_two_line_solid_records_count_and_preview_every_element(self):
        report=deck.inspect(self.multiline());self.assertTrue(report['ok'],report['errors'])
        self.assertEqual(report['counts']['solids'],2)
        original=deck.inspect(solver.render(solver.DEFAULT).decode())
        self.assertEqual(report['mesh'],original['mesh'])
    def test_incomplete_element_block_cannot_pass_on_partial_counts(self):
        report=deck.inspect(self.multiline().replace('*END','*ELEMENT_SOLID\n123,1\n*END'))
        self.assertFalse(report['ok']);self.assertTrue(any('缺少节点连接行' in e for e in report['errors']))
    def test_higher_order_solid_is_rejected_instead_of_silently_linearized(self):
        text=self.multiline();lines,cards=deck.blocks(text);b=next(c for c in cards if c['key']=='*ELEMENT_SOLID')
        index=b['data'][1];values=deck.fields(lines[index]);values[-1]='16';lines[index]=','.join(values)+'\n'
        report=deck.inspect(''.join(lines));self.assertFalse(report['ok'])
        self.assertTrue(any('高阶' in e for e in report['errors']))
    def test_jc_shear_and_eroding_friction_edits_preserve_other_fields(self):
        text=self.johnson();before=deck.inspect(text);mat=before['materials'][0];contact=before['contacts'][0]
        self.assertEqual(mat['editableFields'],['density','shear']);self.assertEqual(contact['id'],1)
        self.assertEqual((contact['static'],contact['dynamic']),(.2,.15))
        result=deck.edit(text,[{**mat,'shear':90000},{**contact,'static':.3}])
        self.assertEqual(result['materials'][0]['shear'],90000);self.assertEqual(result['materials'][0]['young'],210000)
        self.assertIn('300,400,.5,.01,1,1700,293,1\n',result['text'])
        self.assertIn('         1BALL TO TARGET\n',result['text'])
        self.assertEqual(sum(a!=b for a,b in zip(text.splitlines(),result['text'].splitlines())),2)
    def test_jc_does_not_pretend_that_changing_e_alone_updates_solid_stiffness(self):
        text=self.johnson();mat=deck.inspect(text,False)['materials'][0]
        with self.assertRaisesRegex(ValueError,'不能单独修改'):deck.edit(text,[{**mat,'young':70000}])

    def test_ciphertext_persists_and_key_never_returns(self):
        with tempfile.TemporaryDirectory(prefix='fengzhuang-settings-check-') as directory:
            path=Path(directory)/'gpt.json'
            with patch.object(gpt_settings,'PATH',path),patch.object(gpt_settings,'_protect',side_effect=lambda b,decrypt=False:b[::-1]):
                key='test-key-with-no-real-access-1234'
                result=gpt_settings.save({'model':'test-model','apiKey':key})
                self.assertTrue(result['configured']);self.assertNotIn(key,path.read_text())
                self.assertNotIn(key,json.dumps(result));self.assertEqual(gpt_settings.credentials(),(key,'test-model'))
                gpt_settings.save({'model':'second-model','apiKey':''})
                self.assertEqual(gpt_settings.credentials(),(key,'second-model'))


if __name__=='__main__':unittest.main()
