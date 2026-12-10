'use strict';
(() => {
  const $=id=>document.getElementById(id);
  const model={files:{},original:'',current:'',lines:[],report:null,fieldDirty:false,busy:false,page:0};
  async function api(path,body,signal) {
    const response=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal}:{cache:'no-store',signal});
    const data=await response.json();if(!response.ok)throw Error(data.error||'操作未完成，请稍后重试。');return data;
  }
  const el=(tag,text)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;return e;};
  function renderKeywordPlan(container,plan) {
    container.replaceChildren();container.hidden=!plan?.changes?.length;
    if(container.hidden)return;
    const labels={density:'密度',young:'弹性模量 E',poisson:'泊松比',shear:'剪切模量 G',static:'静摩擦系数',dynamic:'动摩擦系数',vx:'VX',vy:'VY',vz:'VZ'};
    container.append(el('h3','本次实际字段修改'),el('p','数值使用 K 文件原单位。以下记录对应已写入文件的数值。','helper'));
    const table=el('table'),head=el('tr');
    ['关键字 / 行号','修改对象','字段','修改前 → 修改后'].forEach(label=>head.append(el('th',label)));
    const thead=el('thead');thead.append(head);table.append(thead);const body=el('tbody');
    for(const change of plan.changes)for(const field of change.fields){
      const row=el('tr'),kind={material:'材料',contact:'接触',velocity:'部件'}[change.kind]||'对象';
      row.append(el('td',change.keyword+' / 第 '+change.line+' 行'),el('td',kind+(change.target===null?'（未编号）':' '+change.target)),
        el('td',labels[field.field]||field.field),el('td',String(field.before)+' → '+String(field.after)));body.append(row);
    }
    table.append(body);container.append(table);
  }
  function feedback(id,text){$(id).textContent=text;}
  function busy(value){
    model.busy=value;
    $('deck-dialog').querySelectorAll('input,select,textarea,button').forEach(e=>{if(!['close-deck','cancel-deck-interpret'].includes(e.id))e.disabled=value;});
    if(!value){$('create-deck-task').disabled=!model.report?.ok;if(model.report)showKeyword();}
  }
  function configChanged(config){window.dispatchEvent(new CustomEvent('gpt-settings-changed',{detail:config}));}
  let savedProvider='';
  function showProvider(){
    const useApi=$('gpt-provider').value==='api';$('gpt-api-fields').hidden=!useApi;$('gpt-model').required=useApi;
    $('check-gpt').textContent='测试指令改K';$('gpt-check-report').hidden=true;
    $('provider-help').textContent=useApi?'使用独立 API 凭据与相应额度。':'使用官方 Codex 客户端已有的 ChatGPT 登录；参数解析由该客户端完成。';
  }
  $('gpt-provider').onchange=showProvider;
  $('open-settings').onclick=async()=>{
    $('settings-dialog').showModal();$('gpt-key').value='';
    try {
      const config=await api('/api/gpt/settings');$('gpt-model').value=config.model;
      savedProvider=config.provider||'api';$('gpt-provider').value=savedProvider;showProvider();
      if(savedProvider==='codex'){feedback('settings-feedback',config.message||'请检查本机 Codex 登录。');return;}
      feedback('settings-feedback',config.keyConfigured?'已有凭据。留空 API Key 可保留原设置。':'请填写自己的 API Key 和账户可用模型。');
    }catch(e){feedback('settings-feedback',e.message);}
  };
  $('close-settings').onclick=()=>{$('gpt-key').value='';$('settings-dialog').close();};
  $('settings-dialog').addEventListener('close',()=>{$('gpt-key').value='';});
  $('gpt-settings-form').onsubmit=async event=>{
    event.preventDefault();
    $('gpt-check-report').hidden=true;
    const payload={provider:$('gpt-provider').value||'api',apiKey:$('gpt-key').value,model:$('gpt-model').value.trim()};
    $('gpt-key').value='';
    try {
      const result=await api('/api/gpt/settings',payload);configChanged(result);
      savedProvider=result.provider||payload.provider;
      if(savedProvider==='codex'){feedback('settings-feedback',result.message||'连接方式已保存。');return;}
      feedback('settings-feedback',result.configured?'设置已保存。可检查连接，然后返回页面输入需求。':'设置已保存，请补充 API Key。');
    }catch(e){feedback('settings-feedback',e.message);}
  };
  $('check-gpt').onclick=async()=>{
    if(($('gpt-provider').value||'api')!==savedProvider){feedback('settings-feedback','请先保存当前连接方式。');return;}
    if($('gpt-key').value){feedback('settings-feedback','请先保存新凭据，再检查连接。');return;}
    const controls=$('gpt-settings-form').querySelectorAll('input,select,button');controls.forEach(e=>{e.disabled=true;});
    $('check-gpt').disabled=true;$('gpt-check-report').hidden=true;
    const controller=new AbortController(),started=Date.now();let expired=false;
    const status=()=>feedback('settings-feedback','正在实际测试 GPT → K 文件修改，已等待 '+Math.floor((Date.now()-started)/1000)+' 秒…');
    status();const ticker=setInterval(status,2000),timeout=setTimeout(()=>{expired=true;controller.abort();},120000);
    try{
      const r=await api('/api/gpt/check-keywords',{},controller.signal);feedback('settings-feedback',r.message);
      if(r.artifacts?.['report.html']){$('gpt-check-report').href=r.artifacts['report.html'];$('gpt-check-report').hidden=false;}
    }
    catch(e){feedback('settings-feedback',expired?'验收等待超过120秒，尚未确认通过。可查看本机验收记录。':e.message);}
    finally{clearInterval(ticker);clearTimeout(timeout);controls.forEach(e=>{e.disabled=false;});$('check-gpt').disabled=false;}
  };
  function resetImport(){
    renderKeywordPlan($('deck-plan'),null);
    model.files={};model.original='';model.current='';model.lines=[];model.report=null;model.fieldDirty=false;model.loadError='';model.large=false;
    $('deck-files').value='';$('deck-folder').value='';$('deck-root').replaceChildren();$('deck-inspection').hidden=true;
    $('deck-diff').textContent='';$('deck-units').checked=false;$('deck-unit-system').value='mm-N-s-t';$('post-node').value='';
    $('post-contact').value='1';$('post-axis').value='z';$('scan-values').value='';
    $('deck-instruction').value='';feedback('deck-feedback','');
  }
  $('nav-import').onclick=()=>{if(model.busy)return;resetImport();$('deck-dialog').showModal();};
  $('close-deck').onclick=()=>{$('deck-dialog').close();};
  async function loadDeckFiles(input){
    if(model.busy)return;
    const files=Array.from(input.files||[]);
    model.files={};model.loadError='';$('deck-root').replaceChildren();
    const total=files.reduce((s,f)=>s+f.size,0);
    if(files.length>200||total>128*1024*1024){model.loadError='最多选择 200 个文件，总量不超过 128 MiB；请减少所选文件或联系管理员。';feedback('deck-feedback',model.loadError);return;}
    busy(true);
    feedback('deck-feedback','正在读取所选文件，大模型可能需要一些时间…');
    try {
      const bundle={};
      for(const file of files){
        const name=file.webkitRelativePath||file.name;
        if(Object.hasOwn(bundle,name))throw Error('选中了重名文件，请使用不同名称的包含文件。');
        const bytes=await file.arrayBuffer();let text;
        try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}catch{text=new TextDecoder('gb18030').decode(bytes);}
        bundle[name]=text;
      }
      model.files=bundle;$('deck-root').replaceChildren();
      Object.keys(bundle).forEach(name=>{const option=el('option',name);option.value=name;$('deck-root').append(option);});
      let recommendation='';
      if(total>64*1024*1024&&$('profile').value==='msmpi'&&$('memory').value==='20m'&&($('deck-ncpu').value===''||$('deck-ncpu').value==='1')){
        $('profile').value='smp_sp';$('memory').value='120m';$('deck-ncpu').value='4';
        recommendation=' 大文件已建议采用本机验证过的 SMP 单精度、4 核、120m；可在运行设置中调整。';
      }
      feedback('deck-feedback','已选择 '+files.length+' 个文件，选择主文件后点击“读取模型”。'+recommendation);
    }catch(e){model.loadError=e.message;feedback('deck-feedback',e.message);}
    finally{busy(false);}
  }
  $('deck-files').onchange=()=>loadDeckFiles($('deck-files'));
  $('deck-folder').onchange=()=>loadDeckFiles($('deck-folder'));
  function field(container,label,value,id){
    const row=el('label',label);row.className='field';const input=el('input');input.type='number';input.step='any';input.value=String(value);input.id=id;
    input.addEventListener('input',()=>{model.fieldDirty=true;feedback('deck-feedback','参数已修改，生成任务前会应用并校验。');});
    row.append(input);container.append(row);
  }
  function showReport(report){
    renderKeywordPlan($('deck-plan'),report.plan);
    model.report=report;model.current=report.text;model.large=report.text.length>32*1024*1024;model.lines=model.large?[]:report.text.split(/\r\n|\n|\r/);
    $('deck-source').readOnly=model.large;$('recheck-deck').disabled=model.large;$('deck-source').value=model.large?'文件较大，网页不加载完整原文；原始文件和下载模型保留完整内容。':report.text;model.fieldDirty=false;
    $('deck-inspection').hidden=false;
    const c=report.counts;feedback('deck-counts',`${c.nodes} 个节点 · ${c.solids+c.shells} 个单元 · ${c.parts} 个部件 · ${c.keywords} 张关键字卡片`);
    $('deck-checks').replaceChildren(...report.errors.concat(report.warnings).map(text=>el('li',text)));
    $('deck-fields').replaceChildren();const oldScan=$('scan-block').value;
    $('scan-block').replaceChildren();const none=el('option','不扫描，计算单组');none.value='';$('scan-block').append(none);
    report.materials.forEach(m=>{
      const card=el('section');card.className='material-edit';card.append(el('h3','材料 '+m.id+' · '+m.key));
      if(m.editable){
        const grid=el('div');grid.className='three-fields';
        const labels={density:'密度（原文件单位）',young:'弹性模量（原文件单位）',poisson:'泊松比',shear:'剪切模量 G（原文件单位）'};
        const keys=m.editableFields||['density','young','poisson'];
        for(const key of keys)field(grid,labels[key],m[key],'deck-'+m.block+'-'+key);
        card.append(grid);
        if(m.editNote)card.append(el('p',m.editNote));
        if(keys.includes('young')){const option=el('option','材料 '+m.id);option.value=String(m.block);$('scan-block').append(option);}
      } else card.append(el('p','此本构请在关键字原文中修改；未修改的卡片将原样保留。'));
      $('deck-fields').append(card);
    });
    report.contacts.forEach(c=>{
      const card=el('section');card.className='material-edit';card.append(el('h3',c.key));
      const grid=el('div');grid.className='two-fields';field(grid,'静摩擦系数',c.static,'deck-'+c.block+'-static');field(grid,'动摩擦系数',c.dynamic,'deck-'+c.block+'-dynamic');card.append(grid);$('deck-fields').append(card);
    });
    (report.velocities||[]).forEach(v=>{
      const card=el('section');card.className='material-edit';card.append(el('h3','部件 '+v.partId+' · 初始速度'));
      card.append(el('p',`原文件速度向量：(${v.vx}, ${v.vy}, ${v.vz})`));
      if(v.editable){for(const k of v.editableFields||['scale'])field(card,k==='scale'?'速度倍率（1为不变）':k.toUpperCase()+'（原模型速度单位）',k==='scale'?1:v[k],'deck-'+v.block+'-'+k);}
      card.append(el('p',v.editNote));$('deck-fields').append(card);
    });
    (report.boundaries||[]).forEach(b=>{
      const card=el('section');card.className='material-edit';card.append(el('h3','节点集合 '+b.id+' · 边界约束（CID '+b.coordinateSystem+'）'));
      if(b.editable){const grid=el('div');grid.className='three-fields';for(const [key,label] of [['fix_x','X 平动'],['fix_y','Y 平动'],['fix_z','Z 平动']])field(grid,label+'（0释放 / 1固定）',b[key],'deck-'+b.block+'-'+key);card.append(grid)}
      card.append(el('p',b.editable?b.editNote:'存在重复集合边界，暂不支持自动修改。'));$('deck-fields').append(card);
    });
    (report.controls||[]).forEach(c=>{
      const card=el('section');card.className='material-edit';card.append(el('h3','计算终止时间'));
      if(c.editable)field(card,'终止时间 ENDTIM（s）',c.endtime,'deck-'+c.block+'-endtime');
      card.append(el('p',c.editable?c.editNote:'存在多个终止卡，暂不支持自动修改。'));$('deck-fields').append(card);
    });
    feedback('deck-intent-status','现有材料编号：'+report.materials.map(m=>m.id).join('、')+'。文字指令可修改开放的材料、接触、速度、边界及终止时间字段。');
    if(Array.from($('scan-block').options).some(o=>o.value===oldScan))$('scan-block').value=oldScan;
    $('create-deck-task').disabled=!report.ok;
    if(report.diff!==undefined)$('deck-diff').textContent=report.diff||'本次没有字段变化。';
    listKeywords();
  }
  function listKeywords(){
    const filter=$('keyword-filter').value.trim().toUpperCase();
    const prefix=filter.startsWith('*')?filter:'*'+filter;
    const options=(model.report?.keywords||[]).filter(k=>k.key.startsWith(prefix)||k.key.includes('_'+filter)).slice(0,300);
    $('deck-keyword').replaceChildren();
    for(const card of options){const o=el('option',card.key+' · 第 '+card.line+' 行');o.value=String(card.block);$('deck-keyword').append(o);}
    model.page=0;showKeyword();
  }
  function showKeyword(){
    const block=model.report?.keywords.find(k=>String(k.block)===$('deck-keyword').value);
    if(model.large){$('keyword-preview').textContent=block?block.key+' · 第 '+block.line+' 行；文件较大，请使用 LS-PrePost 或下载文件查看完整原文。':'没有匹配的关键字。';$('keyword-page').textContent='';$('keyword-prev').disabled=true;$('keyword-next').disabled=true;return;}
    const lines=model.lines;
    const pages=block?Math.max(1,Math.ceil(block.lines/80)):1;
    model.page=Math.min(model.page,pages-1);
    $('keyword-preview').textContent=block?lines.slice(block.line-1+model.page*80,Math.min(block.line-1+block.lines,block.line-1+(model.page+1)*80)).join('\n'):'没有匹配的关键字；可调整过滤条件。';
    $('keyword-page').textContent=(model.page+1)+' / '+pages;
    $('keyword-prev').disabled=model.page===0;$('keyword-next').disabled=model.page>=pages-1;
  }
  $('keyword-filter').oninput=listKeywords;
  $('deck-keyword').onchange=()=>{model.page=0;showKeyword();};
  $('keyword-prev').onclick=()=>{if(model.page>0)model.page--;showKeyword();};
  $('keyword-next').onclick=()=>{model.page++;showKeyword();};
  $('inspect-deck').onclick=async()=>{
    if(model.busy)return;busy(true);
    feedback('deck-feedback','正在解析模型和网格引用，大模型可能需要一些时间…');
    try{
      if(!Object.keys(model.files).length)throw Error(model.loadError||'请先选择模型文件。');
      const report=await api('/api/deck/inspect',{files:model.files,root:$('deck-root').value});
      model.original=report.text;showReport(report);feedback('deck-feedback',report.ok?'模型已读取。可修改材料和接触，或直接生成任务。':'请先处理结构检查中的问题。');
    }catch(e){feedback('deck-feedback',e.message);}
    finally{busy(false);}
  };
  async function prepare(){
    if(!model.report)throw Error('请先读取模型。');
    if(!model.large&&$('deck-source').value!==model.current){
      if(model.fieldDirty)throw Error('原文和表单都已修改，请先校验原文后重新填写参数，避免覆盖修改。');
      showReport(await api('/api/deck/inspect',{text:$('deck-source').value}));
    }
    if(model.fieldDirty){
      const edits=[];
      for(const card of model.report.materials.concat(model.report.contacts,model.report.velocities||[],model.report.boundaries||[],model.report.controls||[]).filter(c=>c.editable)){
        const keys=card.editableFields||(card.key.startsWith('*MAT')?['density','young','poisson']:['static','dynamic']);const values={};
        for(const key of keys){const raw=$('deck-'+card.block+'-'+key).value;if(!raw.trim()||!Number.isFinite(Number(raw)))throw Error('请填写有效的材料或接触数值。');values[key]=Number(raw);}
        if(keys.some(k=>values[k]!==card[k]))edits.push({block:card.block,...values});
      }
      showReport(await api('/api/deck/edit',{text:model.current,edits}));
    }
    if(!model.report.ok)throw Error('请先处理模型结构检查中的错误。');
  }
  $('apply-deck').onclick=async()=>{if(model.busy)return;busy(true);try{await prepare();feedback('deck-feedback','参数已写入当前草稿，差异可在关键字中查看。');}catch(e){feedback('deck-feedback',e.message);}finally{busy(false);}};
  $('recheck-deck').onclick=async()=>{if(model.busy)return;busy(true);try{showReport(await api('/api/deck/inspect',{text:$('deck-source').value}));feedback('deck-feedback','原文已重新读取。请核对检查结果。');}catch(e){feedback('deck-feedback',e.message);}finally{busy(false);}};
  $('interpret-deck').onclick=async()=>{
    if(model.busy)return;
    if(!$('deck-units').checked){feedback('deck-intent-status','请先确认原文件单位体系，再生成修改预览。');return;}
    if(!$('deck-instruction').value.trim()){feedback('deck-intent-status','请先输入要修改的关键字参数。');return;}
    busy(true);const controller=new AbortController();model.previewController=controller;
    const started=Date.now();let expired=false;
    $('interpret-deck').textContent='正在生成修改预览…';$('cancel-deck-interpret').hidden=false;
    const status=()=>feedback('deck-intent-status','正在处理修改预览，已等待 '+Math.floor((Date.now()-started)/1000)+' 秒。完成后会显示 K 文件差异。');
    const maxWait=model.large?360000:150000;
    status();const ticker=setInterval(status,2000);const timeout=setTimeout(()=>{expired=true;controller.abort();},maxWait);
    try{await prepare();const r=await api('/api/deck/interpret',{text:model.current,instruction:$('deck-instruction').value,units:$('deck-unit-system').value||'mm-N-s-t',withMesh:false},controller.signal);showReport(r);feedback('deck-intent-status',r.note||'修改预览已生成，请查看下方关键字差异。');feedback('deck-feedback','修改预览已生成，请核对差异后生成分析任务。');}
    catch(e){const text=e.name==='AbortError'?(expired?'等待超过'+Math.round(maxWait/1000)+'秒，本次预览未保存模型或提交计算。':'已停止等待，本次预览未保存模型或提交计算。'):e.message;feedback('deck-intent-status',text);feedback('deck-feedback',text);}
    finally{clearInterval(ticker);clearTimeout(timeout);model.previewController=null;$('interpret-deck').textContent='生成修改预览';$('cancel-deck-interpret').hidden=true;busy(false);}
  };
  $('cancel-deck-interpret').onclick=()=>model.previewController?.abort();
  $('create-deck-task').onclick=async()=>{
    if(model.busy)return;busy(true);feedback('deck-feedback','正在保存独立模型快照…');
    try {
      await prepare();if(!$('deck-units').checked)throw Error('请确认模型单位后再生成任务。');
      const raw=$('scan-values').value.trim();const values=raw?raw.split(/[,，、\s]+/).map(Number):[];
      if(values.some(v=>!Number.isFinite(v)||v<=0))throw Error('扫描列表必须为正数，用逗号分开。');
      const node=$('post-node').value.trim(),contact=$('post-contact').value.trim();
      const payload={deckText:model.current,originalText:model.original,label:$('deck-label').value.trim(),units:$('deck-unit-system').value||'mm-N-s-t',
        scanValues:values,scanBlock:$('scan-block').value===''?null:Number($('scan-block').value),
        post:{node:node?Number(node):null,contact:contact?Number(contact):null,axis:$('post-axis').value},
        profile:$('profile').value||'msmpi',ncpu:Number($('deck-ncpu').value),memory:$('memory').value||'20m',licenseServer:$('license').value,
        instruction:$('deck-instruction').value.trim()};
      await api('/api/batches/preview',payload);const task=await api('/api/batches/create',payload);
      $('deck-dialog').close();window.dispatchEvent(new CustomEvent('workbench-task-created',{detail:{id:task.id}}));
    }catch(e){feedback('deck-feedback',e.message);}finally{busy(false);}
  };
  window.addEventListener('workbench-edit-deck',async event=>{
    if(model.busy)return;resetImport();$('deck-dialog').showModal();busy(true);
    try{
      const draft=event.detail;model.original=draft.text;
      showReport(await api('/api/deck/inspect',{text:draft.text}));$('deck-label').value=draft.label+'（修改）';
      $('post-node').value=draft.post?.node??'';$('post-axis').value=draft.post?.axis||'z';$('post-contact').value=draft.post?.contact??'';$('deck-unit-system').value=draft.unitSystem||'mm-N-s-t';$('deck-units').checked=!!draft.knownUnits;
    }catch(e){feedback('deck-feedback',e.message);}finally{busy(false);}
  });
})();
