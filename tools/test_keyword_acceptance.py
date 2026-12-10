import json
import io
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import keyword_acceptance as check, task_intent, keyword_deck as deck, batch_tasks


class KeywordAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='keyword-acceptance-contract-')
        self.root=Path(self.temp.name)/'checks'
        self.patches=[patch.object(check,'ROOT',self.root),patch.object(task_intent,'parser_name',return_value='test_contract')]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()
    def response(self,young=1000,extra=None,operation='generate'):
        report=deck.inspect(check.fixture(),False)
        material=next(m for m in report['materials'] if m['id']==2);velocity=report['velocities'][0]
        edits=[{'block':material['block'],'scope':'material','partIds':[],'young':young},
               {'block':velocity['block'],'scope':'velocity','partIds':[2],'scale':2}]
        if extra:edits[0].update(extra)
        return {'supported':True,'note':'contract only','operation':operation,'edits':edits}
    def test_contract_exercises_real_edits_without_claiming_live_model_or_solving(self):
        with patch.object(task_intent,'request_json',return_value=self.response()) as request,patch.object(batch_tasks,'queue') as queue:
            result=check.run()
        self.assertTrue(result['ok']);self.assertFalse(result['testedModelResponse'])
        self.assertEqual(result['verification'],'contract');request.assert_called_once();queue.assert_not_called()
        folder=self.root/result['id'];saved=json.loads((folder/'report.json').read_text('utf-8'))
        self.assertEqual(saved,result);self.assertTrue((folder/'report.html').is_file())
        self.assertEqual((folder/'input.k').read_text('utf-8'),check.fixture())
        self.assertEqual(deck.inspect((folder/'edited.k').read_text('utf-8'),False)['materials'][1]['young'],1000)
        self.assertIn('接口合同',result['message']);self.assertFalse(result['submitted'])
    def test_wrong_material_value_is_reported_as_failure(self):
        with patch.object(task_intent,'request_json',return_value=self.response(young=2000)):
            result=check.run()
        self.assertFalse(result['ok']);self.assertFalse(result['testedModelResponse'])
        self.assertFalse(result['checks'][0]['passed']);self.assertTrue((self.root/result['id']/'edited.k').is_file())
    def test_unrequested_change_in_same_row_cannot_pass(self):
        with patch.object(task_intent,'request_json',return_value=self.response(extra={'density':9e-9})):
            result=check.run()
        self.assertFalse(result['ok'])
        preserved=next(c for c in result['checks'] if c['name']=='目标行内未指定字段保留')
        self.assertFalse(preserved['passed'])
    def test_model_failure_is_saved_without_fabricating_an_output(self):
        with patch.object(task_intent,'request_json',side_effect=ValueError('test connection failure')):
            result=check.run()
        self.assertFalse(result['ok']);self.assertEqual(result['verification'],'not_completed')
        self.assertEqual(result['outputSha256'],'');self.assertNotIn('edited.k',result['artifacts'])
        self.assertIn('test connection failure',(self.root/result['id']/'report.html').read_text('utf-8'))
    def test_model_error_text_is_escaped_in_the_html_report(self):
        with patch.object(task_intent,'request_json',return_value={'supported':False,'note':'<script>bad()</script>','edits':[]}):
            result=check.run()
        html=(self.root/result['id']/'report.html').read_text('utf-8')
        self.assertFalse(result['ok']);self.assertNotIn('<script>',html);self.assertIn('&lt;script&gt;',html)
    def test_solve_intent_cannot_pass_or_start_a_solver(self):
        with patch.object(task_intent,'request_json',return_value=self.response(operation='solve')),patch.object(batch_tasks,'queue') as queue:
            result=check.run()
        self.assertFalse(result['ok']);queue.assert_not_called()
    def test_output_write_error_cannot_leave_a_success_verdict(self):
        original=Path.write_text
        def write(path,*args,**kwargs):
            if path.name=='changes.diff':raise OSError('test output write failure')
            return original(path,*args,**kwargs)
        with patch.object(task_intent,'request_json',return_value=self.response()),patch.object(Path,'write_text',write):
            result=check.run()
        self.assertFalse(result['ok']);self.assertFalse(result['testedModelResponse'])
        self.assertNotIn('changes.diff',result['artifacts']);self.assertNotIn('href="changes.diff"',(self.root/result['id']/'report.html').read_text('utf-8'))
    def test_only_named_artifacts_can_be_read(self):
        for identifier,name in [('keyword-check-0123456789ab','../gpt.json'),('../outside','report.json'),('keyword-check-0123456789ab','auth.json')]:
            with self.subTest(identifier=identifier,name=name),self.assertRaises(ValueError):check.artifact(identifier,name)
    def test_parallel_check_is_rejected_before_requesting_a_model(self):
        check.LOCK.acquire()
        try:
            with patch.object(task_intent,'request_json') as request,self.assertRaisesRegex(ValueError,'正在执行'):
                check.run()
            request.assert_not_called()
        finally:check.LOCK.release()
    def test_cli_contract_success_cannot_return_a_live_success_exit_code(self):
        report={'id':'keyword-check-0123456789ab','ok':True,'testedModelResponse':False,'message':'contract only'}
        with patch.object(check,'run',return_value=report),patch('sys.argv',['keyword_acceptance','--no-open']),redirect_stdout(io.StringIO()) as output:
            result=check.main()
        self.assertEqual(result,1);self.assertIn('contract only',output.getvalue())
    def test_cli_setup_failure_is_visible_and_returns_failure(self):
        with patch.object(check,'run',side_effect=OSError('test write denied')),patch('sys.argv',['keyword_acceptance','--no-open']),redirect_stdout(io.StringIO()) as output:
            result=check.main()
        self.assertEqual(result,1);self.assertIn('验收未完成',output.getvalue())


if __name__=='__main__':unittest.main()
