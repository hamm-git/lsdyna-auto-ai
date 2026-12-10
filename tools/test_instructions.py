from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from tools import instructions,task_intent,batch_tasks,compression_workbench as app,compression_model,codex_bridge


class IdleThread:
    starts=0
    def __init__(self,**kwargs):IdleThread.latest=kwargs
    def start(self):IdleThread.starts+=1


class InstructionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='instruction-check-');self.root=Path(self.temp.name)
        self.patches=[patch.object(instructions,'ROOT',self.root/'instructions'),patch.object(batch_tasks,'BATCHES',self.root/'batches'),
                      patch.object(instructions.threading,'Thread',IdleThread),patch.object(app,'solver_path',return_value=Path('installed.exe')),
                      patch('tools.gpt_settings.selected_provider',return_value='codex')]
        for p in self.patches:p.start()
        instructions.ACTIVE.clear();IdleThread.starts=0
        self.args={'requestId':'test-request-1234','instruction':'压缩0.01mm并计算','autoRun':True,
                   'base':{**deepcopy(app.DEFAULT),'model':deepcopy(compression_model.DEFAULT)},'youngValues':[70000]}
    def tearDown(self):
        instructions.ACTIVE.clear()
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()
    def parsed(self,operation):
        return {'payload':{**self.args,'label':'checked model','parser':'codex_chatgpt'},'operation':operation,'note':''}
    def test_same_request_is_idempotent(self):
        first=instructions.start(self.args);second=instructions.start(self.args)
        self.assertEqual(first['id'],second['id']);self.assertEqual(IdleThread.starts,1)
        with self.assertRaises(ValueError):instructions.start({**self.args,'instruction':'different'})
    def test_generation_instruction_never_starts_solver(self):
        job=instructions.start(self.args)
        with patch.object(task_intent,'interpret',return_value=self.parsed('generate')),patch.object(batch_tasks,'queue') as queue:
            instructions._execute(job['id'],self.args)
        result=instructions.inspect(job['id']);queue.assert_not_called()
        self.assertEqual(result['status'],'generated')
        task=batch_tasks.read(result['task_id']);path=batch_tasks.folder(task['id'])/'case-0001/compression.k'
        self.assertEqual(app.render(app.parse(path.read_bytes())),path.read_bytes())
    def test_solve_instruction_submits_exactly_once(self):
        job=instructions.start(self.args)
        with patch.object(task_intent,'interpret',return_value=self.parsed('solve')),patch.object(batch_tasks,'queue') as queue:
            instructions._execute(job['id'],self.args)
        result=instructions.inspect(job['id'])
        queue.assert_called_once_with({'id':result['task_id'],'mode':'resume'});self.assertEqual(result['status'],'submitted')
    def test_auto_run_checkbox_is_respected(self):
        args={**self.args,'autoRun':False};job=instructions.start(args)
        with patch.object(task_intent,'interpret',return_value=self.parsed('solve')),patch.object(batch_tasks,'queue') as queue:
            instructions._execute(job['id'],args)
        queue.assert_not_called();self.assertEqual(instructions.inspect(job['id'])['status'],'generated')
    def test_failed_parse_cannot_create_model_or_solve(self):
        job=instructions.start(self.args)
        with patch.object(task_intent,'interpret',side_effect=ValueError('unsupported')),patch.object(batch_tasks,'create') as create,patch.object(batch_tasks,'queue') as queue:
            instructions._execute(job['id'],self.args)
        create.assert_not_called();queue.assert_not_called();self.assertEqual(instructions.inspect(job['id'])['status'],'error')
    def test_submission_failure_preserves_created_model(self):
        job=instructions.start(self.args)
        with patch.object(task_intent,'interpret',return_value=self.parsed('solve')),patch.object(batch_tasks,'queue',side_effect=ValueError('busy')):
            instructions._execute(job['id'],self.args)
        result=instructions.inspect(job['id']);self.assertEqual(result['status'],'error');self.assertTrue(batch_tasks.folder(result['task_id']).is_dir())
    def imported(self,post=None,shared=False,velocity=False):
        text=app.render(app.DEFAULT).decode().replace('*END','*DATABASE_BNDOUT\n0.001\n*END')
        if shared:text=text.replace('2,1,2\n','2,1,1\n')
        if velocity:text=text.replace('*END','*INITIAL_VELOCITY_GENERATION\n2,2,0,0,0,-249,0,0\n0,0,0,0,0,0,0,0\n*END')
        parent=batch_tasks.create({'deckText':text,'units':'mm-N-s-t','label':'Imported impact fixture',
                                  'post':post or {'node':4,'axis':'x','contact':None}})
        case=parent['cases'][0]
        args={'requestId':'imported-request-1234','instruction':'材料2改为85 GPa并计算','autoRun':True,
              'target':{'taskId':parent['id'],'caseId':case['id'],'sha256':case['sha256']}}
        return parent,args,text
    def execute_recorded_thread(self):
        call=IdleThread.latest;call['target'](*call['args'])
    def test_imported_command_changes_real_deck_and_preserves_source_and_monitor(self):
        from tools import keyword_deck
        parent,args,text=self.imported();report=keyword_deck.inspect(text,False)
        data={'supported':True,'operation':'generate','note':'',
              'edits':[{'block':report['materials'][1]['block'],'young':85000},
                       {'block':report['contacts'][0]['block'],'static':.4,'dynamic':.3}]}
        with patch.object(task_intent,'request_json',return_value=data) as gpt,patch.object(batch_tasks,'queue') as queue:
            job=instructions.start(args);self.execute_recorded_thread()
        record=instructions.inspect(job['id']);self.assertEqual(record['status'],'generated');queue.assert_not_called()
        child=batch_tasks.read(record['task_id']);source=batch_tasks.folder(child['id'])/'case-0001'
        result=keyword_deck.inspect((source/'compression.k').read_text('utf-8'),False)
        self.assertEqual(result['materials'][1]['young'],85000);self.assertEqual(result['contacts'][0]['static'],.4)
        self.assertIn('*DATABASE_BNDOUT\n0.001\n',(source/'compression.k').read_text('utf-8'))
        self.assertEqual((batch_tasks.folder(parent['id'])/'case-0001/compression.k').read_text('utf-8'),text)
        self.assertEqual((source/'original.k').read_text('utf-8'),text)
        self.assertEqual(child['derivedFrom'],args['target']);self.assertEqual(child['post'],parent['post'])
        context=gpt.call_args.args[1];self.assertEqual(context['parts'][1]['material'],2)
        self.assertNotIn('nodes',context)
        self.assertEqual(record['keywordPlan']['outputSha256'],child['cases'][0]['sha256'])
        detail=batch_tasks.case_detail(child['id'],'case-0001')
        self.assertEqual(detail['keywordPlan'],record['keywordPlan'])
        self.assertEqual([c['kind'] for c in detail['keywordPlan']['changes']],['material','contact'])
        plan_path=instructions.ROOT/'plans'/(child['id']+'.json')
        plan=json.loads(plan_path.read_text('utf-8'));plan['outputSha256']='0'*64
        plan_path.write_text(json.dumps(plan),encoding='utf-8')
        self.assertNotIn('keywordPlan',batch_tasks.case_detail(child['id'],'case-0001'))

    def test_imported_crlf_instruction_plan_survives_reopening(self):
        from tools import keyword_deck
        text=app.render(app.DEFAULT).decode().replace('\n','\r\n')
        parent=batch_tasks.create({'deckText':text,'units':'mm-N-s-t'})
        case=parent['cases'][0];args={'requestId':'crlf-request-1234','instruction':'材料2改为1GPa',
            'target':{'taskId':parent['id'],'caseId':case['id'],'sha256':case['sha256']}}
        block=keyword_deck.inspect(text,False)['materials'][1]['block']
        data={'supported':True,'operation':'generate','note':'','edits':[{'block':block,'young':1000}]}
        with patch.object(task_intent,'request_json',return_value=data):
            job=instructions.start(args);self.execute_recorded_thread()
        record=instructions.inspect(job['id']);self.assertEqual(record['status'],'generated')
        detail=batch_tasks.case_detail(record['task_id'],'case-0001')
        self.assertIn('\r\n',detail['source'])
        self.assertEqual(detail['keywordPlan']['inputSha256'],case['sha256'])
        self.assertEqual(detail['keywordPlan']['outputSha256'],detail['case']['sha256'])
        path=batch_tasks.folder(record['task_id'])/'case-0001/compression.k'
        path.write_bytes(path.read_bytes()+b'$ tampered\r\n')
        self.assertNotIn('keywordPlan',batch_tasks.case_detail(record['task_id'],'case-0001'))

    def test_imported_run_only_keeps_input_and_never_guesses_monitor_node(self):
        parent,args,text=self.imported({'node':None,'axis':'z','contact':None})
        with patch.object(task_intent,'request_json',return_value={'supported':True,'operation':'solve','note':'','edits':[]}),patch.object(batch_tasks,'queue') as queue:
            job=instructions.start(args);self.execute_recorded_thread()
        record=instructions.inspect(job['id']);self.assertEqual(record['status'],'submitted')
        queue.assert_called_once_with({'id':record['task_id'],'mode':'resume'})
        child=batch_tasks.read(record['task_id']);self.assertEqual(child['cases'][0]['sha256'],args['target']['sha256'])
        self.assertIsNone(child['post']['node']);self.assertIsNone(child['post']['contact'])
    def test_imported_stale_archive_cannot_reach_gpt_or_solver(self):
        parent,args,text=self.imported()
        (batch_tasks.folder(parent['id'])/'case-0001/compression.k').write_text(text+'$ changed\n',encoding='utf-8')
        with patch.object(task_intent,'request_json') as gpt,patch.object(batch_tasks,'queue') as queue:
            with self.assertRaisesRegex(ValueError,'版本'):instructions.start(args)
        gpt.assert_not_called();queue.assert_not_called()
    def test_imported_units_must_have_been_confirmed(self):
        parent,args,text=self.imported();parent['units']={};batch_tasks.persist(batch_tasks.folder(parent['id']),parent)
        with patch.object(task_intent,'request_json') as gpt:
            with self.assertRaisesRegex(ValueError,'单位'):instructions.start(args)
        gpt.assert_not_called()
    def test_imported_case_path_cannot_escape_archive(self):
        parent,args,text=self.imported();args['target']['caseId']='../outside'
        with self.assertRaisesRegex(ValueError,'编号'):instructions.start(args)
    def test_unsupported_imported_instruction_cannot_create_or_submit(self):
        parent,args,text=self.imported()
        with patch.object(task_intent,'request_json',return_value={'supported':False,'note':'Unsupported geometry','edits':[]}),patch.object(batch_tasks,'create') as create,patch.object(batch_tasks,'queue') as queue:
            job=instructions.start(args);self.execute_recorded_thread()
        self.assertEqual(instructions.inspect(job['id'])['status'],'error');create.assert_not_called();queue.assert_not_called()
    def test_imported_auto_run_checkbox_controls_submission(self):
        parent,args,text=self.imported();args['autoRun']=False
        with patch.object(task_intent,'request_json',return_value={'supported':True,'operation':'solve','note':'','edits':[]}),patch.object(batch_tasks,'queue') as queue:
            job=instructions.start(args);self.execute_recorded_thread()
        queue.assert_not_called();self.assertEqual(instructions.inspect(job['id'])['status'],'generated')
    def test_imported_gpt_cannot_change_material_identifiers(self):
        from tools import keyword_deck
        parent,args,text=self.imported();block=keyword_deck.inspect(text,False)['materials'][0]['block']
        with patch.object(task_intent,'request_json',return_value={'supported':True,'operation':'solve','note':'','edits':[{'block':block,'id':99}]}),patch.object(batch_tasks,'create') as create:
            job=instructions.start(args);self.execute_recorded_thread()
        self.assertIn('不支持的字段',instructions.inspect(job['id'])['message']);create.assert_not_called()
    def test_shared_material_cannot_silently_modify_an_unrequested_part(self):
        from tools import keyword_deck
        parent,args,text=self.imported(shared=True);block=keyword_deck.inspect(text,False)['materials'][0]['block']
        data={'supported':True,'operation':'solve','note':'','edits':[{'block':block,'young':85000,'scope':'part','partIds':[2]}]}
        with patch.object(task_intent,'request_json',return_value=data),patch.object(batch_tasks,'create') as create:
            job=instructions.start(args);self.execute_recorded_thread()
        self.assertIn('共享材料',instructions.inspect(job['id'])['message']);create.assert_not_called()
    def test_explicit_material_change_applies_to_all_referencing_parts(self):
        from tools import keyword_deck
        parent,args,text=self.imported(shared=True);block=keyword_deck.inspect(text,False)['materials'][0]['block']
        data={'supported':True,'operation':'generate','note':'','edits':[{'block':block,'young':85000,'scope':'material','partIds':[]}]}
        with patch.object(task_intent,'request_json',return_value=data):
            job=instructions.start(args);self.execute_recorded_thread()
        record=instructions.inspect(job['id']);self.assertEqual(record['status'],'generated')
        child=batch_tasks.read(record['task_id']);source=(batch_tasks.folder(child['id'])/'case-0001/compression.k').read_text('utf-8')
        result=keyword_deck.inspect(source,False);self.assertEqual([p['material'] for p in result['parts']],[1,1])
        self.assertEqual(result['materials'][0]['young'],85000)
    def test_velocity_instruction_creates_an_independent_keyword_snapshot(self):
        from tools import keyword_deck
        parent,args,text=self.imported(velocity=True);v=keyword_deck.inspect(text,False)['velocities'][0]
        args['instruction']='把飞射物速度提高两倍'
        data={'supported':True,'operation':'generate','note':'速度变为原来的2倍','edits':[{'block':v['block'],'scope':'velocity','partIds':[2],'scale':2}]}
        with patch.object(task_intent,'request_json',return_value=data),patch.object(batch_tasks,'queue') as queue:
            job=instructions.start(args);self.execute_recorded_thread()
        result=instructions.inspect(job['id']);self.assertEqual(result['status'],'generated');queue.assert_not_called()
        child=batch_tasks.read(result['task_id']);source=(batch_tasks.folder(child['id'])/'case-0001/compression.k').read_text('utf-8')
        self.assertEqual(keyword_deck.inspect(source,False)['velocities'][0]['vz'],-498)
        self.assertEqual((batch_tasks.folder(parent['id'])/'case-0001/compression.k').read_text('utf-8'),text)
    def test_velocity_instruction_cannot_modify_a_different_part(self):
        from tools import keyword_deck
        parent,args,text=self.imported(velocity=True);v=keyword_deck.inspect(text,False)['velocities'][0]
        data={'supported':True,'operation':'generate','note':'','edits':[{'block':v['block'],'scope':'velocity','partIds':[5],'scale':2}]}
        with patch.object(task_intent,'request_json',return_value=data),patch.object(batch_tasks,'create') as create:
            job=instructions.start(args);self.execute_recorded_thread()
        self.assertEqual(instructions.inspect(job['id'])['status'],'error');create.assert_not_called()


class CodexBridgeTests(unittest.TestCase):
    def test_json_only_parser_has_no_shell_apps_or_mcp_tools(self):
        def run(args,**kwargs):
            self.assertIn('--ephemeral',args);self.assertEqual(args[args.index('--sandbox')+1],'read-only')
            self.assertIn('shell_tool',args);self.assertIn('unified_exec',args);self.assertIn('apps',args)
            self.assertIn('--ignore-user-config',args);self.assertIn('mcp_servers={}',args)
            self.assertIn('plugins',args);self.assertIn('hooks',args)
            self.assertFalse(any(item.startswith('mcp_servers.') for item in args))
            state=next(item.split('=',1)[1] for item in args if item.startswith('sqlite_home='))
            self.assertTrue(Path(json.loads(state)).is_dir())
            self.assertFalse(any(item.lower().startswith('codex_home=') for item in args))
            output=Path(args[args.index('--output-last-message')+1]);output.write_text('{"young_mpa":70000}',encoding='utf-8')
            return SimpleNamespace(returncode=0,stdout=b'',stderr=b'')
        with patch.object(codex_bridge,'status',return_value={'signedIn':True}),patch.object(codex_bridge,'_run',side_effect=run):
            self.assertEqual(codex_bridge.translate('parse',{'instruction':'70 GPa'},{}),{'young_mpa':70000})
    def test_default_model_preserves_user_selection_without_loading_tools(self):
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'CODEX_HOME':directory}):
            Path(directory,'config.toml').write_text('model="account-model"\n[mcp_servers.example]\ncommand="unused"',encoding='utf-8')
            self.assertEqual(codex_bridge.default_model(),'account-model')
    def test_invalid_model_configuration_does_not_change_parser_boundaries(self):
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'CODEX_HOME':directory}):
            Path(directory,'config.toml').write_text('model=["unexpected"]',encoding='utf-8')
            self.assertEqual(codex_bridge.default_model(),'')
    def test_fatal_config_error_is_not_confused_with_temp_permission_warning(self):
        result=SimpleNamespace(returncode=1,stdout=b'',stderr=b'WARNING: access is denied at temporary alias\nError loading config.toml: invalid transport')
        with patch.object(codex_bridge,'status',return_value={'signedIn':True}),patch.object(codex_bridge,'_run',return_value=result):
            with self.assertRaisesRegex(ValueError,'invalid transport'):codex_bridge.translate('parse',{}, {})
    def test_api_key_environment_is_not_forwarded(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'dummy','CODEX_API_KEY':'dummy'}):
            env=codex_bridge.environment();self.assertNotIn('OPENAI_API_KEY',env);self.assertNotIn('CODEX_API_KEY',env)
    def test_not_chatgpt_signed_in_never_falls_back_to_api(self):
        with patch.object(codex_bridge,'status',return_value={'signedIn':False}),patch.object(codex_bridge,'_run') as run:
            with self.assertRaises(ValueError):codex_bridge.translate('parse',{}, {})
        run.assert_not_called()
    def test_permission_failure_is_reported_without_exposing_client_logs(self):
        result=SimpleNamespace(returncode=1,stdout=b'',stderr=b'unable to open database file: sensitive-path')
        with patch.object(codex_bridge,'status',return_value={'signedIn':True}),patch.object(codex_bridge,'_run',return_value=result):
            with self.assertRaisesRegex(ValueError,'普通 Windows 桌面') as caught:codex_bridge.translate('parse',{}, {})
        self.assertNotIn('sensitive-path',str(caught.exception))
    def test_connection_check_requires_an_actual_validated_model_response(self):
        with patch('tools.gpt_settings.selected_provider',return_value='codex'),patch.object(task_intent,'request_json',return_value={'young_mpa':70000}) as request:
            result=task_intent.check_connection();request.assert_called_once()
            self.assertTrue(result['testedModelResponse'])
    def test_connection_check_rejects_unexpected_model_response(self):
        with patch('tools.gpt_settings.selected_provider',return_value='codex'),patch.object(task_intent,'request_json',return_value={'young_mpa':True}):
            with self.assertRaisesRegex(ValueError,'未返回预期参数'):task_intent.check_connection()
    def test_app_server_permission_is_not_misreported_as_state_directory_failure(self):
        result=SimpleNamespace(returncode=1,stdout=b'',stderr=b'Error: failed to initialize in-process app-server client: access is denied')
        with patch.object(codex_bridge,'status',return_value={'signedIn':True}),patch.object(codex_bridge,'_run',return_value=result):
            with self.assertRaisesRegex(ValueError,'本地服务') as caught:codex_bridge.translate('parse',{}, {})
        self.assertNotIn('状态目录',str(caught.exception))


if __name__=='__main__':unittest.main()
