/* Direct Python batch workflow. Each reviewed case is tied to its manifest. */
window.BatchPanel=function BatchPanel(){
 const h=React.createElement;
 const local=location.protocol==='http:'&&location.hostname==='127.0.0.1';
 const [base,setBase]=React.useState(null),[label,setLabel]=React.useState('压缩材料参数对比');
 const [values,setValues]=React.useState('50000,70000,90000');
 const [ncpu,setNcpu]=React.useState('1'),[memory,setMemory]=React.useState('20m');
 const [profile,setProfile]=React.useState('msmpi'),[server,setServer]=React.useState('');
 const [proposal,setProposal]=React.useState(null),[busy,setBusy]=React.useState(false),[message,setMessage]=React.useState('');
 const [list,setList]=React.useState([]),[taskId,setTaskId]=React.useState(''),[task,setTask]=React.useState(null);
 const [caseId,setCaseId]=React.useState(''),[detail,setDetail]=React.useState(null),[view,setView]=React.useState('模型');
 const [edit,setEdit]=React.useState(null);
 const [instruction,setInstruction]=React.useState(''),[gpt,setGpt]=React.useState(null);
 React.useEffect(()=>{setEdit(detail?JSON.parse(JSON.stringify(detail.case.parameters)):null)},[detail?.case.sha256]);
 async function api(path,data){
  const response=await fetch(path,data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{cache:'no-store'});
  const out=await response.json();if(!response.ok)throw Error(out.error||response.statusText);return out;
 }
 async function baseline(){
  const data=await api('/api/compression');setBase(data);setServer(data.licenseServer||'');setProposal(null);
 }
 React.useEffect(()=>{
  if(!local)return;let alive=true;
  api('/api/batches/config').then(c=>{if(alive)setGpt(c)}).catch(()=>{});
  Promise.all([api('/api/compression'),api('/api/batches')]).then(([b,t])=>{
   if(!alive)return;setBase(b);setServer(b.licenseServer||'');setList(t);if(t.length)setTaskId(t[0].id)
  }).catch(e=>setMessage(e.message));
  return ()=>{alive=false};
 },[]);
 React.useEffect(()=>{
  if(!local)return;let alive=true,timer;
  async function pollList(){
   try{
    const items=await api('/api/batches');
    if(alive){setList(items);const active=items.find(t=>t.active);if(active)setTaskId(prev=>prev===active.id?prev:active.id)}
   }catch(e){if(alive)setMessage(e.message)}
   if(alive)timer=setTimeout(pollList,1800)
  }
  pollList();return ()=>{alive=false;clearTimeout(timer)}
 },[]);
 React.useEffect(()=>{
  if(!local||!taskId){setTask(null);setDetail(null);return}
  setDetail(null);
  let alive=true,timer;
  async function refresh(){
   try{
    const t=await api('/api/batches/'+taskId);
    if(!alive)return;
    setTask(t);
    if(!t.cases.some(c=>c.id===caseId)){setCaseId(t.cases[0].id);setDetail(null)}
    else{
     const d=await api('/api/batches/'+taskId+'/'+caseId);
     if(alive)setDetail(d)
    }
   }catch(e){if(alive)setMessage(e.message)}
   if(alive)timer=setTimeout(refresh,1600);
  }
  refresh();return ()=>{alive=false;clearTimeout(timer)}
 },[taskId,caseId]);
 function field(name,value,change,type='text'){
  return h('label',{key:name},name,h('input',{type,value,onChange:e=>{change(e.target.value);setProposal(null)}}))
 }
 async function preview(){
  setBusy(true);
  try{
   if(!base)throw Error('材料和接触数据尚未加载');
   const parts=values.trim().split(/[,，、\s]+/);if(parts.some(x=>x===''))throw Error('请填写弹性模量列表');
   const payload={label,base:base.values,youngValues:parts.map(Number),profile,ncpu:Number(ncpu),memory,licenseServer:server};
   const data=await api('/api/batches/preview',payload);setProposal({payload,data});setMessage('请核对下方工况后生成批次。');
  }catch(e){setMessage(e.message)}finally{setBusy(false)}
 }
 async function interpret(){
  if(!base)return;setBusy(true);
  try{
   const d=await api('/api/batches/interpret',{instruction,base:base.values,profile,ncpu:Number(ncpu),memory,licenseServer:server});
   setProposal({payload:d.payload,data:d.preview});setMessage(d.note||'GPT 已整理参数，请核对工况后生成。');
  }catch(e){setMessage(e.message)}finally{setBusy(false)}
 }
 async function create(){
  if(!proposal)return;setBusy(true);
  try{const t=await api('/api/batches/create',proposal.payload);setTaskId(t.id);setTask(t);setCaseId(t.cases[0].id);setDetail(null);setProposal(null);setMessage('已生成 '+t.cases.length+' 个独立工况和 K 文件。')}
  catch(e){setMessage(e.message)}finally{setBusy(false)}
 }
 async function action(mode){
  if(!taskId)return;setBusy(true);
  try{const d=await api(mode==='stop'?'/api/batches/stop':'/api/batches/start',{id:taskId,mode});setMessage(d.message)}
  catch(e){setMessage(e.message)}finally{setBusy(false)}
 }
 async function selectTask(id){
  if(!id)return;
  try{await api('/api/batches/select',{id});setTaskId(id);setCaseId('');setDetail(null)}
  catch(e){setMessage(e.message)}
 }
 async function saveCase(){
  if(!detail||!edit)return;setBusy(true);
  try{const d=await api('/api/batches/update',{id:taskId,case:caseId,sha256:detail.case.sha256,parameters:edit});setDetail(d);setMessage('已保存此工况，并从 K 文件回读确认。')}
  catch(e){setMessage(e.message)}finally{setBusy(false)}
 }
 function editMaterial(i,key,value){
  setEdit(prev=>({...prev,materials:prev.materials.map((m,j)=>j===i?{...m,[key]:Number(value)}:m)}))
 }
 const file=f=>'/batch-files/'+taskId+'/'+caseId+'/'+f;
 const curves=detail?.curves,pairs=curves?.force_displacement||[];
 let graph=null;
 if(pairs.length){
  const xmax=Math.max(...pairs.map(r=>r[1])), ymax=Math.max(...pairs.map(r=>r[2]));
  if(xmax>0&&ymax>0)graph=h('svg',{viewBox:'0 0 520 190',height:190,width:'100%',role:'img','aria-label':'本次 LS-DYNA 接触力–压缩位移'},
   h('path',{d:'M70 20 V150 H490',stroke:'#bac8d2',fill:'none'}),
   h('polyline',{points:pairs.map(r=>(70+r[1]/xmax*410)+','+(150-r[2]/ymax*125)).join(' '),fill:'none',stroke:'#6ddbc0',strokeWidth:2}),
   h('text',{x:4,y:20,fill:'white',fontSize:12},ymax.toPrecision(4)+' N'),
   h('text',{x:380,y:174,fill:'white',fontSize:12},xmax.toPrecision(4)+' mm'))
 }
 return h('section',{className:'batch-panel'},h('h3',null,'Python 批量仿真'),
  !local?h('p',null,'请通过「启动仿真工作台.cmd」打开本机操作页。'):null,
  h('p',null,'当前模板：双试块准静态压缩。批次使用当前保存的材料与接触，扫描上试块弹性模量。'),
  h('label',null,'GPT 建模指令',h('textarea',{rows:2,value:instruction,style:{width:'100%',font:'inherit',padding:8},
    placeholder:'上试块弹性模量分别为 50、70、90 GPa，摩擦系数改为静摩擦 0.25、动摩擦 0.18，其余沿用当前参数。',
    onChange:e=>{setInstruction(e.target.value);setProposal(null)}})),
  h('button',{disabled:busy||!gpt?.configured||!instruction.trim(),onClick:interpret},'GPT 解析并预览工况'),
  h('p',null,gpt?.configured?'GPT 模型：'+gpt.model:'页面 GPT 尚未连接。参数表可以直接生成批次；API 接入需要工作台进程中的 OPENAI_API_KEY 和 OPENAI_MODEL。'),
  base&&h('p',null,'基础 K 版本：'+base.revision.slice(0,12)+'　静/动摩擦：'+base.values.contact.static+' / '+base.values.contact.dynamic),
  h('fieldset',{disabled:busy||!local},h('legend',null,'工况与启动参数'),
   h('div',{className:'batch-fields'},field('任务名称',label,setLabel),field('上试块弹性模量列表（MPa）',values,setValues),
    field('CPU / MPI 进程数',ncpu,setNcpu,'number'),field('内存参数',memory,setMemory),
    h('label',null,'启动方式',h('select',{value:profile,onChange:e=>{setProfile(e.target.value);setProposal(null)}},
      h('option',{value:'msmpi'},'LS-Run MS-MPI 单精度'),h('option',{value:'smp'},'SMP 双精度'))),
    field('许可服务器（端口@主机名）',server,setServer)),
   h('button',{onClick:()=>baseline().catch(e=>setMessage(e.message))},'重新读取当前材料与接触'),' ',
   h('button',{onClick:preview},'预览工况')),
  proposal&&h('div',null,h('p',null,proposal.data.cases.map(c=>c.id+' = '+c.parameters.materials[1].young+' MPa').join('；')),
   h('button',{disabled:busy,onClick:create},'确认并生成 K 文件')),
  h('p',{role:'status'},message),
  h('label',null,'已有任务　',h('select',{value:taskId,onChange:e=>selectTask(e.target.value)},
   h('option',{value:''},'选择任务'),list.map(t=>h('option',{key:t.id,value:t.id},t.label+' · '+t.phase+' · '+t.id)))),
  task?.id===taskId&&h('div',null,h('h4',null,task.label+' · '+task.phase),
   h('p',null,'提交配置：'+task.settings.profile+' · '+task.settings.ncpu+' 核/进程 · '+task.settings.memory),
   h('button',{disabled:busy||task.phase==='运行中',onClick:()=>action('resume')},'计算未运行工况'),' ',
   h('button',{disabled:busy||task.phase==='运行中',onClick:()=>action('retry')},'续算并重试失败工况'),' ',
   h('button',{disabled:busy||task.phase!=='运行中',onClick:()=>action('stop')},'停止批次'),' ',
   h('a',{href:'/batch-files/'+taskId+'/task/summary.csv',download:'summary.csv'},'下载批次汇总'),
   h('div',{style:{overflowX:'auto'}},h('table',null,h('thead',null,h('tr',null,...['工况','E（MPa）','状态','尝试','信息'].map(x=>h('th',{key:x},x)))),
    h('tbody',null,task.cases.map(c=>h('tr',{key:c.id,style:{background:c.id===caseId?'#2d455a':undefined}},
     h('td',null,h('button',{onClick:()=>{setCaseId(c.id);setDetail(null)}},c.id)),h('td',null,c.parameters.materials[1].young),
     h('td',null,c.phase),h('td',null,c.attempt),h('td',null,c.message||'')))))),
   detail?.task_id===taskId&&detail.case.id===caseId&&h('div',null,h('p',null,detail.case.id+' · K 文件 SHA-256 '+detail.case.sha256),
    ['模型','材料/接触','K 文件','日志','结果'].map(v=>h('button',{key:v,onClick:()=>setView(v)},v)),
    view==='材料/接触'&&edit&&h('fieldset',{disabled:busy||detail.case.attempt>0},
      h('legend',null,'此工况的材料与接触'),
      edit.materials.map((m,i)=>h('div',{className:'batch-fields',key:i},h('strong',null,i?'上试块':'下试块'),
        ...[['density','密度（t/mm³）'],['young','弹性模量（MPa）'],['poisson','泊松比']].map(([key,text])=>h('label',{key},text,h('input',{type:'number',step:'any',value:m[key],onChange:e=>editMaterial(i,key,e.target.value)}))))),
      h('div',{className:'batch-fields'},...['static','dynamic'].map(key=>h('label',{key},key==='static'?'静摩擦系数':'动摩擦系数',
        h('input',{type:'number',step:'any',value:edit.contact[key],onChange:e=>setEdit(prev=>({...prev,contact:{...prev.contact,[key]:Number(e.target.value)}}))})))),
      h('p',null,'从面部件 '+edit.contact.slave+'，主面部件 '+edit.contact.master),
      h('button',{onClick:saveCase},'保存此工况并回读 K 文件')),
    view==='模型'&&window.ProjectMeshView&&h(window.ProjectMeshView,{key:taskId+caseId,locked:'mesh',data:{mesh:detail.mesh}}),
    view==='K 文件'&&h('div',null,h('p',null,h('a',{href:file('compression.k'),download:'compression.k'},'下载此工况 K 文件')),h('pre',null,detail.source)),
    view==='日志'&&h('pre',null,detail.log||'此工况尚未产生求解日志'),
    view==='结果'&&h('div',null,graph||h('p',null,'尚无可用的本次计算曲线。'+(detail.case.message||'')),
      curves&&h('p',null,'位移来自节点 13；接触力为从面合力幅值。仅在共同时间范围内插值配对。'),
      curves&&['curves.json','force-displacement.csv'].map(f=>h('p',{key:f},h('a',{href:file(f),download:f},f)))))));
};
