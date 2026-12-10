import io
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from tools import compression_workbench as app
from tools import batch_tasks as batch
from tools import task_intent
from tools import compression_model


class Probe:
    def __init__(self,path,body=None,origin=True):
        self.path=path;self.server=SimpleNamespace(server_port=12345)
        raw=json.dumps(body).encode() if body is not None else b''
        self.headers={'Host':'127.0.0.1:12345','Content-Length':str(len(raw))}
        if origin:self.headers['Origin']='http://127.0.0.1:12345'
        self.rfile=io.BytesIO(raw)
    def authorized(self):return app.Handler.authorized(self)
    def send(self,code,data,mime='application/json; charset=utf-8'):self.response=(code,data,mime)


class ApiTests(unittest.TestCase):
    def test_version_and_template_match_new_ui(self):
        for path in ('/api/workbench/info','/api/workbench/template','/','/panel_data/engineering.js'):
            p=Probe(path);app.Handler.do_GET(p);self.assertEqual(p.response[0],200)
        p=Probe('/api/workbench/info');app.Handler.do_GET(p)
        self.assertEqual(p.response[1]['apiVersion'],4)
        self.assertEqual(p.response[1]['parserRevision'],17)
        p=Probe('/api/workbench/template');app.Handler.do_GET(p)
        self.assertEqual(p.response[1]['defaults']['divisions'],2)
        self.assertEqual(p.response[1]['mesh']['meta']['elements'],16)

    def test_private_settings_file_cannot_be_served(self):
        p=Probe('/runs/settings/gpt.json');app.Handler.do_GET(p);self.assertEqual(p.response[0],404)
    def test_static_check_artifact_with_digit_is_accessible(self):
        with tempfile.TemporaryDirectory() as directory:
            f=Path(directory)/'l0.json';f.write_text('{"verdict":"PASS"}',encoding='utf8')
            with patch.object(batch,'artifact',return_value=f) as artifact:
                p=Probe('/batch-files/batch-0123456789ab/case-0001/l0.json');app.Handler.do_GET(p)
            self.assertEqual(p.response[0],200)
            artifact.assert_called_once_with('batch-0123456789ab','case-0001','l0.json')
    def test_keyword_acceptance_route_preserves_a_failed_verdict(self):
        from tools import keyword_acceptance
        with patch.object(keyword_acceptance,'run',return_value={'ok':False,'message':'contract failure','testedModelResponse':False}):
            p=Probe('/api/gpt/check-keywords',{});app.Handler.do_POST(p)
        self.assertEqual(p.response[0],200);self.assertFalse(p.response[1]['ok'])
    def test_keyword_acceptance_artifacts_use_a_filename_allowlist(self):
        from tools import keyword_acceptance
        with tempfile.TemporaryDirectory() as directory,patch.object(keyword_acceptance,'ROOT',Path(directory)):
            folder=Path(directory)/'keyword-check-0123456789ab';folder.mkdir();(folder/'input.k').write_bytes(b'*KEYWORD\n*END\n')
            p=Probe('/api/gpt/checks/keyword-check-0123456789ab/input.k');app.Handler.do_GET(p)
            self.assertEqual(p.response[0],200);self.assertEqual(p.response[1],b'*KEYWORD\n*END\n')
            p=Probe('/api/gpt/checks/keyword-check-0123456789ab/auth.json');app.Handler.do_GET(p);self.assertEqual(p.response[0],404)

    def test_origin_and_body_shape_are_checked(self):
        p=Probe('/api/deck/inspect',{},origin=False);app.Handler.do_POST(p);self.assertEqual(p.response[0],403)
        p=Probe('/api/deck/inspect',[]);app.Handler.do_POST(p);self.assertEqual(p.response[0],400)

    def test_import_inspect_and_edit_routes(self):
        text=app.render(app.DEFAULT).decode()
        p=Probe('/api/deck/inspect',{'text':text});app.Handler.do_POST(p)
        self.assertTrue(p.response[1]['ok'])
        material=p.response[1]['materials'][0]
        p=Probe('/api/deck/edit',{'text':text,'edits':[{**material,'young':180000}]});app.Handler.do_POST(p)
        self.assertEqual(p.response[0],200);self.assertIn('180000',p.response[1]['diff'])

    def test_binary_only_success_is_not_mislabeled_as_solver_failure(self):
        with tempfile.TemporaryDirectory(prefix='workbench-classify-') as folder:
            run=Path(folder);(run/'console.log').write_text('Normal termination');(run/'binout0000').write_bytes(b'fixture')
            self.assertEqual(batch.classify(run,0)[0],'完成')
            self.assertEqual(batch.classify(run,1)[0],'失败')

    def test_native_post_opens_only_archived_result(self):
        with tempfile.TemporaryDirectory(prefix='workbench-native-post-') as directory:
            root=Path(directory);path=root/'batch-0123456789ab';run=path/'case-0001/attempt-001';run.mkdir(parents=True)
            (run/'d3plot').write_bytes(b'fixture')
            (path/'manifest.json').write_text(json.dumps({'settings':{'profile':'msmpi'},'cases':[{'id':'case-0001','run':'case-0001/attempt-001'}]}))
            exe=root/'install/lsprepost411/lsprepost4.11.exe';exe.parent.mkdir(parents=True);exe.write_bytes(b'fixture')
            with patch.object(batch,'BATCHES',root),patch.object(app,'solver_path',return_value=root/'install/solver.exe'),patch.object(batch.subprocess,'Popen',return_value=SimpleNamespace(pid=123)) as launch:
                result=batch.open_native({'id':path.name,'case':'case-0001','kind':'results'})
                self.assertEqual(result['pid'],123)
                self.assertEqual(launch.call_args.args[0],[str(exe),str((run/'d3plot').resolve())])


class FakeResponse(io.BytesIO):
    def __init__(self,payload):super().__init__(json.dumps(payload).encode())


def response(data):
    return FakeResponse({'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(data)}]}]})


class GptContractTests(unittest.TestCase):
    def setUp(self):
        # API contracts must not depend on the user's saved provider selection.
        self.provider=patch('tools.gpt_settings.selected_provider',return_value='api')
        self.provider.start();self.addCleanup(self.provider.stop)
    def test_supported_parametric_response_is_validated_without_saving_or_solving(self):
        base={**app.DEFAULT,'model':dict(compression_model.DEFAULT)}
        data={'supported':True,'note':'','base':base,'youngValues':[50000,70000],'label':'contract'}
        with patch('tools.gpt_settings.credentials',return_value=('not-a-real-key','test-model')),patch.object(task_intent,'urlopen',return_value=response(data)),patch.object(app,'solver_path',return_value=Path('solver.exe')):
            result=task_intent.interpret({'base':base,'instruction':'Compare 50 and 70 GPa'})
        self.assertEqual(len(result['preview']['cases']),2)
        self.assertEqual(result['preview']['post']['node'],46)
        self.assertEqual(result['payload']['parser'],'openai_api')

    def test_gpt_cannot_edit_an_unlisted_card(self):
        data={'supported':True,'note':'','edits':[{'block':999,'young':1}]}
        with patch('tools.gpt_settings.credentials',return_value=('not-a-real-key','test-model')),patch.object(task_intent,'urlopen',return_value=response(data)):
            with self.assertRaisesRegex(ValueError,'未授权'):
                task_intent.interpret_deck({'text':app.render(app.DEFAULT).decode(),'instruction':'edit','units':'mm-N-s-t'})

    def test_unsupported_model_request_does_not_create_a_task(self):
        base={**app.DEFAULT,'model':dict(compression_model.DEFAULT)}
        with patch('tools.gpt_settings.credentials',return_value=('not-a-real-key','test-model')),patch.object(task_intent,'urlopen',return_value=response({'supported':False,'note':'Unsupported geometry'})):
            with self.assertRaisesRegex(ValueError,'Unsupported'):
                task_intent.interpret({'base':base,'instruction':'Unsupported geometry'})


if __name__=='__main__':unittest.main()
