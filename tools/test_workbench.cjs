const fs=require('fs');
const vm=require('vm');
const assert=require('assert/strict');
const elements=new Map();
class Element {
  constructor(){this.value='';this.hidden=false;this.listeners={};this.classList={toggle(){},add(){},remove(){}};}
  set id(v){this._id=v;elements.set(v,this);} get id(){return this._id;}
  append(...items){this.children=(this.children||[]).concat(items);} replaceChildren(...items){this.children=items;} setAttribute(){} removeAttribute(){}
  addEventListener(name,fn){this.listeners[name]=fn;}
  focus(){}
  querySelectorAll(){return [];} getBoundingClientRect(){return {width:0,height:0};}
  querySelector(selector){this.queries||=new Map();if(!this.queries.has(selector))this.queries.set(selector,new Element());return this.queries.get(selector);}
}
const get=id=>{if(!elements.has(id)){const el=new Element();el.id=id;}return elements.get(id);};
const context={document:{getElementById:get,createElement:()=>new Element()},
  window:{addEventListener(){},dispatchEvent(){}},CustomEvent:class{},
  ResizeObserver:class{observe(){}},setTimeout,location:{protocol:'http:'},devicePixelRatio:1,console,
  crypto:{randomUUID:()=> 'test-ui-request-1234'}};
vm.createContext(context);
const source=fs.readFileSync('panel_data/workbench.js','utf8').replace('  initialize();','  globalThis.ui={state,fillForm,chooseMaterial,collect,setMode,renderTask,setView,drawModel};');
vm.runInContext(source,context);
const ui=context.ui;
const base={materials:[{young:210000,density:7.85e-9,poisson:.3},{young:70000,density:2.7e-9,poisson:.33}],contact:{static:.2,dynamic:.15}};
ui.fillForm({label:'Check',base,youngValues:[70000]});
assert(get('lower-field').hidden&&get('upper-field').hidden);
assert.equal(get('lower-material').value,'steel');
assert.equal(get('upper-material').value,'aluminum');
get('lower-material').value='aluminum';get('lower-material').onchange();
let data=ui.collect();
assert.equal(data.base.materials[0].young,70000);
assert(Math.abs(data.base.materials[0].density-2.7e-9)<1e-18);
assert.equal(data.base.materials[0].poisson,.33);
get('upper-material').value='custom';get('upper-material').onchange();
assert(!get('upper-field').hidden);
get('upper').value='85';get('analysis-form').listeners.input({target:get('upper')});
assert.equal(get('upper-material').value,'custom');
assert.equal(ui.collect().youngValues[0],85000);
ui.setMode('compare');get('upper').value='50,70,90';
assert(!get('upper-field').hidden&&get('upper-material-field').hidden);
assert.deepEqual(Array.from(ui.collect().youngValues),[50000,70000,90000]);
ui.fillForm({label:'Existing custom',base:{...base,materials:[base.materials[0],{young:70000,density:2.7e-9,poisson:.3}]},youngValues:[70000]});
assert.equal(get('upper-material').value,'custom');
assert.equal(ui.collect().base.materials[1].poisson,.3);
console.log('PASS: presets update E/rho/nu together; SI conversion; custom edits; comparison; existing custom data preserved.');
// Synthetic data: no archived user task or model is needed.
const task={id:'batch-aaaaaaaaaaaa',label:'Synthetic example',phase:'全部完成',template:'two_block_compression_v1',settings:{ncpu:1},cases:[{id:'case-0001',parameters:base,phase:'完成',attempt:1,sha256:'a'.repeat(64)}]};
const curves={extraction_version:2,quality:{title:'Synthetic test',status:'PASS',checks:[]},metrics:{samples:2,final_compression_mm:.01,peak_contact_force_N:1,final_contact_force_N:1,final_kinetic_internal_ratio:0,final_kinetic_energy_Nmm:0,final_internal_energy_Nmm:1},force_displacement:[[0,0,0],[1,.01,1]],energy:{time:[0,1],kinetic:[0,0],internal:[0,1]},sources:{},read_warnings:[]};
ui.state.task=task;ui.state.caseId=task.cases[0].id;ui.state.dirty=false;
ui.state.detail={task_id:task.id,case:task.cases[0],source:'actual fixture',log:'native solver log',curves};
ui.renderTask();ui.setView('results');
assert(!get('results-content').hidden);
assert(!get('reextract').hidden);
assert.equal(get('result-quality').textContent,curves.quality.title);
assert(get('result-downloads').children.some(c=>c.download==='report.html'));
get('result-chart').value='energy';get('result-chart').onchange();
assert(get('chart-title').textContent.includes('能量')||get('chart-title').textContent.includes('内能'));
assert.equal(get('run').textContent,'求解已完成');
console.log('PASS: synthetic completed result renders metrics, review warning, energy selector and report download.');
const requests=[];
context.fetch=async(path,options)=>{
  requests.push(path);
  const data=path==='/api/instructions'?{id:'command-0123456789ab',status:'generated',message:'Model generated',task_id:task.id}:
    path==='/api/batches/'+task.id?task:path==='/api/batches/'+task.id+'/'+task.cases[0].id?
    {task_id:task.id,case:task.cases[0],source:'fixture',mesh:{nodes:[],shells:[]},curves}:{id:task.id};
  return {ok:true,json:async()=>data};
};
ui.state.gpt={configured:true,provider:'codex'};
get('instruction').value='只生成压缩模型';get('instruction-auto-run').checked=true;
get('parse-instruction').onclick().then(async()=>{
  assert.equal(requests.filter(p=>p==='/api/instructions').length,1);
  assert(!requests.includes('/api/batches/start'),'Frontend must not submit again after controller execution');
  assert.equal(get('command-status').textContent,'Model generated');
  assert.equal(ui.state.task.id,task.id);
  console.log('PASS: one instruction triggers one controller request and opens the saved task, without duplicate solver submission.');
  const parent=JSON.parse(JSON.stringify(task));parent.id='batch-222222222222';parent.template='imported_keyword_v1';parent.label='Imported model';
  parent.phase='已生成';parent.cases[0].phase='待计算';parent.cases[0].attempt=0;
  parent.cases[0].parameters={kind:'imported',counts:{nodes:16,elements:2}};
  const child=JSON.parse(JSON.stringify(parent));child.id='batch-111111111111';
  ui.state.task=parent;ui.state.caseId=parent.cases[0].id;ui.state.detail={case:parent.cases[0],source:'archived input'};
  ui.state.base=null;ui.state.dirty=false;ui.renderTask();
  assert(!get('analysis-form').hidden,'Imported model must expose the instruction box');
  assert(get('manual-conditions').hidden,'Compression template controls must not apply to an imported model');
  let submitted;
  context.fetch=async(path,options)=>{
    if(path==='/api/instructions')submitted=JSON.parse(options.body);
    const data=path==='/api/instructions'?{id:'command-abcdef012345',status:'generated',message:'Imported model generated',task_id:child.id}:
      path==='/api/batches/'+child.id?child:path==='/api/batches/'+child.id+'/'+child.cases[0].id?
      {task_id:child.id,case:child.cases[0],source:'edited input',mesh:{nodes:[],shells:[]}}:{id:child.id};
    return {ok:true,json:async()=>data};
  };
  get('instruction').value='修改材料2并生成模型';
  get('analysis-form').listeners.input({target:get('instruction')});
  assert.equal(ui.state.dirty,false,'Typing an instruction must not change the archived model');
  await get('parse-instruction').onclick();
  assert.deepEqual(submitted.target,{taskId:parent.id,caseId:parent.cases[0].id,sha256:parent.cases[0].sha256});
  assert(!('base' in submitted),'Imported commands must never use the default compression template');
  assert.equal(ui.state.task.id,child.id);assert.equal(get('page-title').textContent,child.label);
  ui.state.detail.keywordPlan={changes:[{keyword:'*INITIAL_VELOCITY_GENERATION',line:123,kind:'velocity',target:2,fields:[{field:'vz',before:-195,after:-390}]}]};
  ui.renderTask();assert(!get('task-keyword-plan').hidden);
  const planText=e=>[e.textContent||'',...(e.children||[]).map(planText)].join(' ');
  assert(planText(get('task-keyword-plan')).includes('-195 → -390'));
  ui.state.detail.keywordPlan=null;ui.renderTask();assert(get('task-keyword-plan').hidden);

  console.log('PASS: imported model keeps its instruction box, sends the selected snapshot and never substitutes a compression template.');
  ui.state.mesh={nodes:[[0,0,0],[1,0,0],[1,1,0],[0,1,0],[.4,.4,.1],[.6,.4,.1],[.6,.6,.1],[.4,.6,.1]],
    shells:[[5,0,1,2,3],[2,4,5,6,7]],meta:{parts:{'2':'ball','5':'TARGET'}}};ui.renderTask();
  let fills=[],strokes=0;const ctx={scale(){},beginPath(){},moveTo(){},lineTo(){},closePath(){},fill(){fills.push(this.fillStyle);},stroke(){strokes++;},fillText(){}};
  get('model-canvas').getBoundingClientRect=()=>({width:800,height:500});get('model-canvas').getContext=()=>ctx;
  ui.drawModel();assert.equal(fills.length,2);assert.equal(new Set(fills).size,2);
  get('model-part').value='2';fills=[];ui.drawModel();assert.equal(fills.length,1);
  get('model-part').value='*';ui.state.mesh.shells=Array.from({length:6000},(_,i)=>ui.state.mesh.shells[i%2]);
  fills=[];strokes=0;ui.drawModel();assert.equal(fills.length,6000);assert.equal(strokes,0);
  console.log('PASS: full imported surface is drawn without dropping faces or dense wireframe, and parts can be viewed separately.');
  ui.state.mesh={nodes:[],shells:[],meta:{previewUnavailable:'large model'}};ui.renderTask();
  assert(get('model-canvas').hidden);assert(!get('native-preview-status').hidden);
  assert.equal(get('native-model-preview').src,'/api/batches/'+child.id+'/'+child.cases[0].id+'/model-preview.png');
  get('native-model-preview').onload();assert(!get('native-model-preview').hidden);
  assert(get('model-part-control').hidden);assert(!get('open-native-model').hidden);
  ui.state.mesh={nodes:[[0,0,0]],shells:[],meta:{parts:{}}};ui.renderTask();
  assert(get('native-model-preview').hidden);assert(!get('model-canvas').hidden);
  console.log('PASS: large model shows its LS-PrePost image and returns to interactive canvas for smaller meshes.');
  ui.state.base=JSON.parse(JSON.stringify(base));
  ui.state.templateMesh={nodes:[[0,0,0],[1,0,0],[0,1,0]],shells:[[1,0,1,2,2]],meta:{}};
  get('nav-new').onclick();
  assert(!get('model-empty').hidden);assert(get('model-canvas').hidden);assert(get('parse-instruction').disabled);
  get('instruction-example').onclick();
  assert(get('model-empty').hidden);assert(!get('model-canvas').hidden);assert(!get('parse-instruction').disabled);
  assert(get('instruction').value.includes('试块'));assert.equal(get('model-context').textContent,'试块压缩示例');
  get('nav-new').onclick();assert.equal(get('instruction').value,'');
  console.log('PASS: new analysis starts without a model and the compression example is explicitly selected.');
}).catch(error=>{console.error(error);process.exitCode=1;});
