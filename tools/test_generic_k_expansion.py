import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch
from tools import batch_tasks, keyword_deck, task_intent, compression_model, compression_workbench
from copy import deepcopy

class GenericKeywordExpansionTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  base=deepcopy(compression_workbench.DEFAULT);base['materials'][1]['young']=50000;base['model']=deepcopy(compression_model.DEFAULT)
  cls.text=compression_workbench.render(base).decode('utf8')
 def test_boundary_and_termination_preserve_other_fields(self):
  before=keyword_deck.inspect(self.text,False);boundary=next(x for x in before['boundaries'] if x['id']==2);control=before['controls'][0]
  out=keyword_deck.edit(self.text,[{'block':boundary['block'],'fix_x':0},{'block':control['block'],'endtime':.018}],False)
  after=keyword_deck.inspect(out['text'],False);b=next(x for x in after['boundaries'] if x['id']==2)
  self.assertEqual([b['fix_x'],b['fix_y'],b['fix_z']],[0,1,0]);self.assertEqual(after['controls'][0]['endtime'],.018)
  self.assertEqual(before['counts'],after['counts']);self.assertEqual([x['kind'] for x in out['plan']['changes']],['boundary','control'])
 def test_duplicate_or_multiline_boundary_refuses_automatic_change(self):
  duplicate=self.text.replace('*END','*BOUNDARY_SPC_SET\n2,0,1,1,1\n*END')
  self.assertFalse(any(b['editable'] for b in keyword_deck.inspect(duplicate,False)['boundaries'] if b['id']==2))
  multiline=self.text.replace('*BOUNDARY_SPC_SET\n2,0,1,1,0','*BOUNDARY_SPC_SET\n2,0,1,1,0\n3,0,1,1,1')
  self.assertFalse(any(b['editable'] for b in keyword_deck.inspect(multiline,False)['boundaries']))
 def test_invalid_boundary_and_ambiguous_control_rejected(self):
  before=keyword_deck.inspect(self.text,False);b=before['boundaries'][0]
  with self.assertRaises(ValueError):keyword_deck.edit(self.text,[{'block':b['block'],'fix_x':2}],False)
  d=self.text.replace('*END','*CONTROL_TERMINATION\n0.01\n*END')
  self.assertFalse(any(c['editable'] for c in keyword_deck.inspect(d,False)['controls']))
 def test_real_contract_validates_scope_and_reports_changes(self):
  report=keyword_deck.inspect(self.text,False);b=next(x for x in report['boundaries'] if x['id']==2);c=report['controls'][0]
  answer={'supported':True,'note':'','operation':'solve','edits':[{'block':b['block'],'scope':'boundary','partIds':[],'fix_x':0},{'block':c['block'],'scope':'control','partIds':[],'endtime':.018}]}
  with patch.object(task_intent,'request_json',return_value=answer):
   result=task_intent.interpret_deck({'text':self.text,'instruction':'修改集合2和终止时间并计算','units':'mm-N-s-t','withOperation':True,'withMesh':False})
  self.assertEqual(result['operation'],'solve');self.assertEqual(len(result['plan']['changes']),2);self.assertIn('坐标系',result['note'])
 def test_atomic_manifest_retries_transient_windows_sharing_lock(self):
  original=Path.replace;attempts=[]
  def locked_then_replace(path,target):
   attempts.append(1)
   if len(attempts)<3:raise PermissionError('simulated sharing lock')
   return original(path,target)
  with tempfile.TemporaryDirectory() as tmp, patch.object(Path,'replace',locked_then_replace), patch.object(batch_tasks.time,'sleep'):
   target=Path(tmp)/'manifest.json';batch_tasks.atomic(target,{'state':'完成'})
   self.assertEqual(json.loads(target.read_text('utf8'))['state'],'完成');self.assertEqual(len(attempts),3)
 def test_rigid_velocity_si_and_target_safety(self):
  text=self.text.replace('*MAT_ELASTIC\n2,2.7e-09,50000,0.33','*MAT_RIGID\n2,2.7e-09,50000,0.33').replace('*END','*INITIAL_VELOCITY_RIGID_BODY\n2,1.63,0,0,0,0,0,0\n*END')
  report=keyword_deck.inspect(text,False);v=report['velocities'][0];self.assertTrue(v['editable']);self.assertEqual(v['partId'],2)
  answer={'supported':True,'note':'','edits':[{'block':v['block'],'scope':'velocity','partIds':[2],'vx':1.6}]}
  with patch.object(task_intent,'request_json',return_value=answer):
   result=task_intent.interpret_deck({'text':text,'instruction':'刚体部件2的X速度改成1.6米每秒','units':'m-kg-s','withMesh':False})
  actual=keyword_deck.inspect(result['text'],False)['velocities'][0];self.assertEqual([actual['vx'],actual['vy'],actual['vz']],[1.6,0,0])
  self.assertEqual(result['plan']['changes'][0]['target'],2)
  answer['edits'][0]['partIds']=[1]
  with patch.object(task_intent,'request_json',return_value=answer),self.assertRaises(ValueError):task_intent.interpret_deck({'text':text,'instruction':'改速度','units':'m-kg-s','withMesh':False})
 def test_si_result_units_are_explicitly_converted(self):
  from tools import compression_results as cr
  energy={'time':[0,1],'kinetic':[2,3],'internal':[4,5],'hourglass':[0,0],'total':[6,8]}
  with patch.object(cr,'_ascii',return_value=([(0,0),(1,-.002)],[(0,10),(1,20)],energy,{},[])),patch.object(cr,'_binout',side_effect=lambda run,d,f,e,s,n,st:(d,f,e)):
   r=cr.read_results('.',{'node':1,'contact':1,'axis':'z','target':None,'template':'imported','quasistatic':False,'unitSystem':'m-kg-s'})
  self.assertEqual(r['force_displacement'][-1],[1,2,20]);self.assertEqual(r['energy']['kinetic'][-1],3000);self.assertEqual(r['units']['energy'],'N mm');self.assertIn('J',r['unit_conversion'])
 def test_l0_adjudication_rejects_extra_unknown_errors(self):
  report={'errors':["SET_SOLID_TITLE (model.k:2) data card 1: token '1MECH' spans a 10-column field boundary"],'stats':{'nodes':2}}
  with tempfile.TemporaryDirectory() as folder:
   p=Path(folder)/'m.k';p.write_text('*KEYWORD\n*SET_SOLID_TITLE\ntitle\n         1MECH\n*END\n',encoding='utf8')
   context={'ok':True,'counts':{'nodes':2,'solids':1}}
   self.assertIsNotNone(batch_tasks.adjudicate_l0_set_fields(report,p,context))
   self.assertIsNone(batch_tasks.adjudicate_l0_set_fields({**report,'errors':report['errors']+['unknown error']},p,context))
 def test_trial_is_separate_and_only_changes_endcyc(self):
  raw=self.text.encode();trial,end=batch_tasks.imported_trial_input(raw);self.assertEqual(end,.02);self.assertEqual(raw,self.text.encode())
  left,lc=keyword_deck.blocks(self.text);right,rc=keyword_deck.blocks(trial.decode())
  lb=next(b for b in lc if b['key']=='*CONTROL_TERMINATION');rb=next(b for b in rc if b['key']=='*CONTROL_TERMINATION')
  lf=keyword_deck.fields(left[lb['data'][0]]);rf=keyword_deck.fields(right[rb['data'][0]])
  self.assertEqual(float(lf[0]),float(rf[0]));self.assertEqual(float(rf[1]),50)
  self.assertEqual(sum(a!=b for a,b in zip(left,right)),1)
if __name__=='__main__':unittest.main()
