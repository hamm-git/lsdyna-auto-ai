"""Verify a real model response by applying it to a small keyword fixture."""
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import threading
import uuid

ROOT=Path(__file__).resolve().parents[1]/'runs/keyword-checks'
LOCK=threading.Lock()
FILES={'report.json','report.html','input.k','edited.k','changes.diff'}
INSTRUCTION='把材料2的弹性模量改成1 GPa，将飞射物速度变为原来的2倍。仅生成修改预览，不运行计算。'


def fixture():
    from tools import compression_workbench as app
    text=app.render(app.DEFAULT).decode('utf-8').replace('Base block','target').replace('Upper block','projectile')
    return text.replace('*END','*INITIAL_VELOCITY_GENERATION\n2,2,0,0,0,-195,0,0\n0,0,0,0,0,0,0,0\n*END')


def artifact(identifier, filename):
    if not re.fullmatch(r'keyword-check-[0-9a-f]{12}',str(identifier)) or filename not in FILES:
        raise ValueError('验收记录或文件类型无效。')
    path=ROOT/identifier/filename
    if not path.resolve().is_relative_to(ROOT.resolve()):raise ValueError('验收文件不在当前工程记录目录内。')
    return path


def _html(report, diff):
    rows=''.join('<tr><td>'+escape(c['name'])+'</td><td>'+escape(str(c['expected']))+'</td><td>'+
                 escape(str(c['actual']))+'</td><td>'+('通过' if c['passed'] else '未通过')+'</td></tr>' for c in report['checks'])
    links='<a href="input.k">修改前 K</a> · <a href="report.json">检查记录 JSON</a>'
    if 'edited.k' in report['artifacts']:links+=' · <a href="edited.k" download>修改后 K</a>'
    if 'changes.diff' in report['artifacts']:links+=' · <a href="changes.diff">修改差异</a>'
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
            'content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'"><title>指令改 K 验收</title>'
            '<style>body{font:16px/1.65 system-ui,sans-serif;max-width:960px;margin:40px auto;padding:0 24px;color:#243c49}'
            'table{border-collapse:collapse;width:100%}td,th{padding:10px;border:1px solid #cddcdd;text-align:left}'
            'pre{white-space:pre-wrap;background:#f3f7f7;padding:18px}a{color:#126b5f}</style>'
            '<h1>指令改 K 验收</h1><p>'+escape(report['message'])+'</p><p>输入指令：'+escape(INSTRUCTION)+
            '</p><p>解析来源：'+escape(report['parser'])+'；记录时间（UTC）：'+escape(report['created'])+
            '。本检查没有提交求解。</p><table><tr><th>检查项</th><th>预期</th><th>实际</th><th>状态</th></tr>'+rows+
            '</table><p>'+links+'</p><pre>'+escape(diff or report.get('error',''))+'</pre></html>')


def run():
    from tools import keyword_deck as deck, task_intent
    from tools.batch_tasks import atomic
    if not LOCK.acquire(blocking=False):raise ValueError('已有一项关键字验收正在执行，请等待完成。')
    try:
        identifier='keyword-check-'+uuid.uuid4().hex[:12]
        folder=ROOT/identifier;folder.mkdir(parents=True)
        original=fixture();(folder/'input.k').write_text(original,encoding='utf-8',newline='')
        before=deck.inspect(original,False);lines,cards=deck.blocks(original)
        material=next(m for m in before['materials'] if m['id']==2)
        velocity=before['velocities'][0]
        expected_lines={cards[material['block']]['data'][0]+1,cards[velocity['block']]['data'][0]+1}
        report={'id':identifier,'created':datetime.now(timezone.utc).isoformat(),'kind':'keyword_workflow',
                'instruction':INSTRUCTION,'parser':task_intent.parser_name(),'ok':False,'testedModelResponse':False,
                'verification':'not_completed','checks':[],'inputSha256':sha256(original.encode()).hexdigest(),
                'outputSha256':'','submitted':False,'message':'关键字修改验收未完成。'}
        diff=''
        try:
            result=task_intent.interpret_deck({'text':original,'instruction':INSTRUCTION,'units':'mm-N-s-t',
                                             'withOperation':True,'withMesh':False})
            report['parser']=result['parser']
            report['verification']='model_response' if result['parser'] in ('codex_chatgpt','openai_api') else 'contract'
            updated=result['text'];after=deck.inspect(updated,False)
            mat=next(m for m in after['materials'] if m['id']==2);v=after['velocities'][0]
            changed=[i for i,(a,b) in enumerate(zip(original.splitlines(),updated.splitlines()),1) if a!=b]
            input_rows=original.splitlines();output_rows=updated.splitlines()
            preserved=True
            for row,allowed in ((cards[material['block']]['data'][0],{2}),(cards[velocity['block']]['data'][0],{3,4,5})):
                left=deck.fields(input_rows[row]);right=deck.fields(output_rows[row])
                preserved=preserved and len(left)==len(right) and all(a==b for i,(a,b) in enumerate(zip(left,right)) if i not in allowed)
            checks=[('材料2弹性模量（MPa）',1000,mat['young']),('飞射物速度向量（原单位）',[0,0,-390],[v[k] for k in ('vx','vy','vz')]),
                    ('执行意图','generate',result.get('operation')),('只修改目标两行',sorted(expected_lines),changed),
                    ('目标行内未指定字段保留',True,preserved),
                    ('输入行数保留',len(original.splitlines()),len(updated.splitlines())),('节点/单元/部件计数保留',before['counts'],after['counts'])]
            report['checks']=[{'name':name,'expected':expected,'actual':actual,'passed':actual==expected} for name,expected,actual in checks]
            report['ok']=all(c['passed'] for c in report['checks'])
            report['testedModelResponse']=report['ok'] and report['verification']=='model_response'
            report['outputSha256']=sha256(updated.encode()).hexdigest()
            (folder/'edited.k').write_text(updated,encoding='utf-8',newline='')
            diff=result['diff'];(folder/'changes.diff').write_text(diff,encoding='utf-8',newline='')
            if report['ok']:
                report['message']=('真实 GPT → K 文件修改验收通过：材料2为1 GPa、速度为原来2倍，只修改目标两行。'
                                   if report['testedModelResponse'] else '接口合同检查通过；本记录不作为真实 GPT 联网验收。')
            else:report['message']='关键字修改验收未通过，请查看各项检查的实际值。'
        except (ValueError,OSError,KeyError,TypeError,IndexError) as exc:
            report['ok']=False;report['testedModelResponse']=False
            report['error']=str(exc);report['message']='关键字修改验收未通过：'+str(exc)
        report['completed']=datetime.now(timezone.utc).isoformat()
        report['artifacts']={name:f'/api/gpt/checks/{identifier}/{name}' for name in FILES if (folder/name).is_file() or name in ('report.json','report.html')}
        (folder/'report.html').write_text(_html(report,diff),encoding='utf-8')
        atomic(folder/'report.json',report)
        return report
    finally:LOCK.release()


def main():
    import argparse
    import webbrowser
    parser=argparse.ArgumentParser(description='实际调用已配置的GPT，检验自然语言到K文件的材料和速度修改；不运行LS-DYNA。')
    parser.add_argument('--no-open',action='store_true',help='不打开验收报告')
    args=parser.parse_args()
    print('正在调用已配置的 GPT，核对材料和速度关键字修改；不会提交求解。',flush=True)
    try:report=run()
    except (ValueError,OSError) as exc:
        print('验收未完成：'+str(exc),flush=True)
        return 1
    print(report['message'],flush=True)
    path=artifact(report['id'],'report.html').resolve();print(str(path),flush=True)
    if not args.no_open:webbrowser.open(path.as_uri())
    return 0 if report['ok'] and report.get('testedModelResponse') is True else 1


if __name__=='__main__':raise SystemExit(main())
