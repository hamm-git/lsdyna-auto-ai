/* Exercise production UI handlers against the actual keyword API functions. */
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict'),cp=require('child_process');
const backend=String.raw`
import json,sys,tempfile
from pathlib import Path
from unittest.mock import patch
from tools import keyword_deck as deck,batch_tasks as batch,compression_workbench as app
r=json.load(sys.stdin);p=r['path'];d=r['body']
try:
 if p=='fixture':result={'text':app.render(app.DEFAULT).decode()}
 elif p=='jc_fixture':
  from tools.test_engineering import RealKeywordFormatsTests
  result={'text':RealKeywordFormatsTests().johnson()}
 elif p=='/api/deck/inspect':
  text=deck.flatten(d['files'],d['root']) if 'files' in d else d['text'];result={**deck.inspect(text),'text':text}
 elif p=='/api/deck/edit':result=deck.edit(d['text'],d['edits'])
 elif p=='/api/deck/interpret':
  from tools import task_intent
  report=deck.inspect(d['text'],False);target=next(m for m in report['materials'] if m['id']==2)
  data={'supported':True,'note':'材料2弹性模量设为1000 MPa','edits':[{'block':target['block'],'scope':'material','partIds':[],'young':1000}]}
  with patch.object(task_intent,'request_json',return_value=data):result=task_intent.interpret_deck(d)
 elif p=='/api/batches/preview':result=batch.preview(d)
 elif p=='/api/batches/create':
  with tempfile.TemporaryDirectory(prefix='workbench-ui-contract-') as directory:
   with patch.object(batch,'BATCHES',Path(directory)):result=batch.create(d)
 else:raise ValueError('Unexpected test endpoint')
 print(json.dumps(result,ensure_ascii=True))
except Exception as exc:print(json.dumps({'error':str(exc)},ensure_ascii=True))
`;
function call(path,body={}){
 const result=cp.execFileSync('python',['-c',backend],{input:JSON.stringify({path,body}),encoding:'utf8',windowsHide:true});
 return JSON.parse(result);
}
const elements=new Map(),events=new Map(),emitted=[];
class Element{
 constructor(tag='div'){this.tagName=tag.toUpperCase();this._value='';this.children=[];this.listeners={};this.hidden=false;this.checked=false;this.files=[];this.classList={add(){},remove(){},toggle(){}};}
 set id(value){this._id=value;elements.set(value,this);}get id(){return this._id;}
 set value(v){this._value=String(v);}get value(){return this._value;}
 get options(){return this.children;}
 append(...children){this.children.push(...children);if(this.tagName==='SELECT'&&!this.value&&children.length)this.value=children[0].value;}
 replaceChildren(...children){this.children=[];if(this.tagName==='SELECT')this.value='';this.append(...children);}
 addEventListener(type,fn){this.listeners[type]=fn;}
 querySelectorAll(){return [];}
 showModal(){this.open=true;}close(){this.open=false;this.listeners.close?.();}
}
function $(id){if(!elements.has(id)){const e=new Element(['deck-root','scan-block','deck-keyword'].includes(id)?'select':'div');e.id=id;}return elements.get(id);}
const fixture=call('fixture').text;
let lastCreate=null,holdPreview=false,configuration={configured:false,keyConfigured:false,model:''};
const context={document:{getElementById:$,createElement:tag=>new Element(tag)},TextDecoder,
 CustomEvent:class{constructor(type,init){this.type=type;this.detail=init.detail;}},
 window:{addEventListener(type,fn){events.set(type,fn);},dispatchEvent(event){emitted.push(event);events.get(event.type)?.(event);}},
 AbortController,setTimeout,clearTimeout,setInterval,clearInterval,
 fetch:async(path,options)=>{
  const data=options?.body?JSON.parse(options.body):{};let result;
  if(path==='/api/deck/interpret'&&holdPreview)return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>{const e=Error('aborted');e.name='AbortError';reject(e);},{once:true}));
  if(path==='/api/gpt/settings'){
   if(options?.method==='POST')configuration={configured:true,keyConfigured:true,model:data.model};
   result=configuration;
  }else if(path==='/api/gpt/check')result={message:'Test transport only'};
  else if(path==='/api/gpt/check-keywords')result={ok:true,testedModelResponse:false,message:'接口合同测试记录',artifacts:{'report.html':'/api/gpt/checks/keyword-check-0123456789ab/report.html'}};
  else{if(path==='/api/batches/create')lastCreate=data;result=call(path,data);}
  return {ok:!result.error,json:async()=>result};
 },console};
vm.createContext(context);vm.runInContext(fs.readFileSync('panel_data/engineering.js','utf8'),context);
(async()=>{
 await $('open-settings').onclick();assert($('settings-dialog').open);
 $('gpt-model').value='test-model';$('gpt-key').value='non-real-test-key-123456';
 await $('gpt-settings-form').onsubmit({preventDefault(){}});
 assert.equal($('gpt-key').value,'');assert(emitted.some(e=>e.type==='gpt-settings-changed'));
 await $('check-gpt').onclick();assert(!$('gpt-check-report').hidden);assert($('settings-feedback').textContent.includes('接口合同'));
 assert.equal($('gpt-check-report').href,'/api/gpt/checks/keyword-check-0123456789ab/report.html');
 $('close-settings').onclick();
 $('nav-import').onclick();assert($('deck-dialog').open);
 if(process.env.WORKBENCH_LARGE_K){
  const path=process.env.WORKBENCH_LARGE_K,content=fs.readFileSync(path);
  $('deck-files').files=[{name:require('path').basename(path),size:content.length,arrayBuffer:async()=>content.buffer.slice(content.byteOffset,content.byteOffset+content.byteLength)}];
  await $('deck-files').onchange();assert.equal($('deck-root').value,require('path').basename(path));
  console.log('PASS: actual large K file is accepted and appears in the main-file selector ('+content.length+' bytes).');
  $('nav-import').onclick();
 }
 const mainWithInclude=fixture.replace('*END','*INCLUDE\nmesh/extra.k\n*END'),extra='*DEFINE_CURVE\n901\n0,0\n1,1\n';
 const folderFile=(name,content)=>({name:name.split('/').pop(),webkitRelativePath:name,size:Buffer.byteLength(content),arrayBuffer:async()=>Uint8Array.from(Buffer.from(content)).buffer});
 $('deck-folder').files=[folderFile('case/main.k',mainWithInclude),folderFile('case/mesh/extra.k',extra)];
 await $('deck-folder').onchange();assert.equal($('deck-root').value,'case/main.k');await $('inspect-deck').onclick();
 assert(!$('deck-inspection').hidden);assert($('deck-source').value.includes('$ begin include case/mesh/extra.k'));assert($('deck-source').value.includes('*DEFINE_CURVE\n901'));
 $('nav-import').onclick();
 $('deck-files').files=[{name:'main.k',size:fixture.length,arrayBuffer:async()=>Uint8Array.from(Buffer.from(fixture)).buffer}];
 await $('deck-files').onchange();await $('inspect-deck').onclick();
 assert(!$('deck-inspection').hidden);assert($('deck-counts').textContent.includes('16'));
 $('keyword-filter').value='MAT';$('keyword-filter').oninput();
 assert.equal($('deck-keyword').children.length,2);assert($('keyword-preview').textContent.includes('*MAT_ELASTIC'));
 const firstMat=call('/api/deck/inspect',{text:fixture}).materials[0];
 $('deck-'+firstMat.block+'-young').value='180000';$('deck-'+firstMat.block+'-young').listeners.input();
 await $('apply-deck').onclick();assert($('deck-source').value.includes('180000'));
 assert($('deck-diff').textContent.includes('-1,7.85e-09,210000'));
 $('deck-label').value='UI contract check';$('deck-ncpu').value='1';$('profile').value='msmpi';$('memory').value='20m';$('license').value='1055@localhost';
 await $('create-deck-task').onclick();assert.equal(lastCreate,null,'Unconfirmed units reached task creation');
 $('deck-units').checked=true;$('post-node').value='13';
 await $('create-deck-task').onclick();
 assert(lastCreate,'Task creation failed: '+$('deck-feedback').textContent);
 assert(lastCreate.originalText.includes('210000'));assert(lastCreate.deckText.includes('180000'));
 assert.equal(lastCreate.post.node,13);assert(emitted.some(e=>e.type==='workbench-task-created'));
 assert(!$('deck-dialog').open);
 console.log('PASS: settings form clears secrets; import parses actual K; keyword filtering; focused edit and diff; units gate; task snapshot creation. No native solve or live GPT call.');
 const jc=call('jc_fixture').text;
 $('nav-import').onclick();
 $('deck-files').files=[{name:'johnson.k',size:jc.length,arrayBuffer:async()=>Uint8Array.from(Buffer.from(jc)).buffer}];
 await $('deck-files').onchange();await $('inspect-deck').onclick();
 const material=call('/api/deck/inspect',{text:jc}).materials[0];
 const currentIds=[];
 function walk(element){if(element.id)currentIds.push(element.id);for(const child of element.children||[])walk(child);}
 walk($('deck-fields'));
 assert(currentIds.includes('deck-'+material.block+'-shear'));
 assert(!currentIds.includes('deck-'+material.block+'-young'),'JC editor must not present E as an independently supported edit');
 $('deck-'+material.block+'-shear').value='90000';$('deck-'+material.block+'-shear').listeners.input();
 await $('apply-deck').onclick();
 const updated=call('/api/deck/inspect',{text:$('deck-source').value});
 assert.equal(updated.materials[0].shear,90000);assert.equal(updated.materials[0].young,210000);
 assert.equal(updated.contacts[0].id,1);assert($('deck-source').value.includes('         1BALL TO TARGET'));
 console.log('PASS: JC editor exposes G and density, writes G through the real parser and preserves E, plasticity and contact identifiers.');
 $('nav-import').onclick();$('deck-files').files=[{name:'elastic.k',size:fixture.length,arrayBuffer:async()=>Uint8Array.from(Buffer.from(fixture)).buffer}];
 await $('deck-files').onchange();await $('inspect-deck').onclick();$('deck-instruction').value='把材料2弹性模量改成1GPa';
 await $('interpret-deck').onclick();assert($('deck-intent-status').textContent.includes('单位'));
 $('deck-units').checked=true;await $('interpret-deck').onclick();
 assert.equal(call('/api/deck/inspect',{text:$('deck-source').value}).materials[1].young,1000);
 assert(!$('deck-plan').hidden);
 const planText=e=>[e.textContent||'',...(e.children||[]).map(planText)].join(' ');
 assert(planText($('deck-plan')).includes('70000 → 1000'));
 assert(planText($('deck-plan')).includes('*MAT_ELASTIC'));
 assert.equal($('interpret-deck').textContent,'生成修改预览');assert($('cancel-deck-interpret').hidden);
 holdPreview=true;const waiting=$('interpret-deck').onclick();await new Promise(setImmediate);
 assert(!$('cancel-deck-interpret').hidden);$('cancel-deck-interpret').onclick();await waiting;
 assert($('deck-intent-status').textContent.includes('已停止等待'));assert($('cancel-deck-interpret').hidden);
 console.log('PASS: instruction preview shows inline unit errors, applies a structured GPT contract through real K editing and can stop waiting without creating a task.');
})().catch(e=>{console.error(e);process.exitCode=1;});
