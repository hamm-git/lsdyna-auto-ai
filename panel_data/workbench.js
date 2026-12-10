'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const state = {base:null, mesh:null, tasks:[], task:null, detail:null, caseId:'', mode:'single', busy:false,
    dirty:true, view:'model', page:'new', epoch:0, polling:false, parsed:null, gpt:null, templateMesh:null, exampleSelected:false, exampleInstructionInserted:false, showCommandResults:false};
  const camera = {theta:-0.68, phi:0.38, zoom:1, dragging:false};
  let partSignature='',nativePreviewKey='',threeViewer=null;
  const modelDefaults={width:10,depth:10,lowerHeight:10,upperHeight:10,divisions:2,duration:.02,loadMode:'displacement',compression:.01,force:1000};
  function syncLoading() {
    const force=$('model-loadMode').value==='force';
    $('compression-field').hidden=force;$('force-field').hidden=!force;
  }
  // Reference elastic examples, not validated grade-specific material cards.
  const materialExamples = {
    steel:{young:210, rho:7850, poisson:0.3},
    aluminum:{young:70, rho:2700, poisson:0.33}
  };
  function syncMaterialChoices() {
    ['lower','upper'].forEach((key,i)=>{
      const rho=$('material-'+i+'-rho'), poisson=$('material-'+i+'-poisson');
      if (!rho || !poisson) return;
      const match=Object.keys(materialExamples).find(name=>{
        const m=materialExamples[name];
        return Math.abs(Number($(key).value)-m.young)<1e-8 &&
          Math.abs(Number(rho.value)-m.rho)<1e-5 && Math.abs(Number(poisson.value)-m.poisson)<1e-8;
      });
      $(key+'-material').value=match||'custom';
      $(key+'-field').hidden=!!match && !(key==='upper' && state.mode==='compare');
    });
    $('upper-material-field').hidden=state.mode==='compare';
  }
  function chooseMaterial(key,i) {
    const example=materialExamples[$(key+'-material').value];
    if (example) {
      $(key).value=String(example.young);
      $('material-'+i+'-rho').value=String(example.rho);
      $('material-'+i+'-poisson').value=String(example.poisson);
    }
    $(key+'-field').hidden=!!example;
    state.dirty=true; state.parsed=null;
    $('form-feedback').textContent='材料已更新，点击“生成模型”保存当前方案。';
    renderTask();
  }

  async function api(path, body) {
    const response = await fetch(path, body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {cache:'no-store'});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '服务暂时无法处理此操作，请稍后重试。');
    return result;
  }
  function node(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
  }
  function notify(text, error=false) {
    $('run-notice').textContent = text;
    $('run-notice').classList.toggle('error', error);
    $('run-notice').hidden = !text;
  }
  function setBusy(value) {
    state.busy = value;
    $('setup-card').setAttribute('aria-busy', String(value));
    $('analysis-form').querySelectorAll('input,select,textarea,button').forEach(el=>{el.disabled=value;});
    $('nav-new').disabled=value;
    $('nav-history').disabled=value;
    $('nav-import').disabled=value;
    const needsModel=!state.task&&!state.exampleSelected;
    $('generate').disabled = value || !state.base || needsModel;
    $('generate').textContent=value?'正在处理…':'生成模型';
    $('parse-instruction').disabled = value || needsModel || (!state.base&&state.task?.template!=='imported_keyword_v1');
    $('parse-instruction').textContent=value?'正在执行…':state.gpt?.configured?'执行指令':'连接 GPT';
    renderActions();
  }
  function setMode(mode) {
    state.mode = mode;
    for (const kind of ['single','compare']) {
      $('mode-'+kind).classList.toggle('selected', kind===mode);
      $('mode-'+kind).setAttribute('aria-pressed', String(kind===mode));
    }
    $('upper-label').textContent = mode==='single' ? '上试块弹性模量' : '需要对比的弹性模量';
    $('upper-help').textContent = mode==='single' ? '数值越大，材料越难发生弹性变形。' : '用逗号分开，例如 50, 70, 90，每个数值生成一组分析。';
    syncMaterialChoices();
  }
  function materialFields(values) {
    $('extra-materials').replaceChildren();
    values.materials.forEach((m,i) => {
      for (const [key,label,value] of [['rho','密度（kg/m³）',m.density/1e-12],['poisson','泊松比',m.poisson]]) {
        const field = node('label',(i===0?'下试块':'上试块')+label,'field');
        const input = document.createElement('input');
        input.type='number'; input.step='any'; input.id='material-'+i+'-'+key; input.value=String(value);
        field.append(input); $('extra-materials').append(field);
      }
    });
  }
  function fillForm(payload) {
    state.base = JSON.parse(JSON.stringify(payload.base));
    $('label').value = payload.label;
    $('lower').value = String(payload.base.materials[0].young/1000);
    $('upper').value = payload.youngValues.map(v=>v/1000).join(', ');
    $('static-friction').value = String(payload.base.contact.static);
    $('dynamic-friction').value = String(payload.base.contact.dynamic);
    $('ncpu').value = String(payload.ncpu || 1);
    $('memory').value = payload.memory || '20m';
    $('profile').value = payload.profile || 'msmpi';
    $('license').value = payload.licenseServer || '';
    materialFields(payload.base);
    for(const [key,value] of Object.entries(payload.base.model||modelDefaults))$('model-'+key).value=String(value);
    syncLoading();
    setMode(payload.youngValues.length>1?'compare':'single');
    syncMaterialChoices();
  }
  function positive(value,label) {
    const num=Number(value);
    if (!String(value).trim() || !Number.isFinite(num) || num<=0) throw new Error('请填写有效的'+label+'，数值应大于零。');
    return num;
  }
  function collect() {
    if (!state.base) throw new Error('尚未读到分析模板，请先启动本机工作台。');
    const base=JSON.parse(JSON.stringify(state.base));
    base.materials[0].young=positive($('lower').value,'下试块弹性模量')*1000;
    const tokens=$('upper').value.trim().split(/[,，、\s]+/);
    if (state.mode==='single' && tokens.length!==1) throw new Error('单组分析请填写一个数值；多个材料请切换到“材料对比”。');
    const values=tokens.map(v=>positive(v,'上试块弹性模量')*1000);
    if (values.length>100) throw new Error('每次最多比较 100 组材料。');
    base.materials[1].young=values[0];
    base.model={};
    for(const key of Object.keys(modelDefaults))base.model[key]=key==='loadMode'?$('model-'+key).value:positive($('model-'+key).value,'模型尺寸或加载数值');
    base.materials.forEach((m,i)=>{
      m.density=positive($('material-'+i+'-rho').value,'材料密度')*1e-12;
      m.poisson=Number($('material-'+i+'-poisson').value);
      if (!Number.isFinite(m.poisson) || m.poisson<=-1 || m.poisson>=0.5) throw new Error('泊松比应大于 -1 且小于 0.5。');
    });
    base.contact.static=Number($('static-friction').value);
    base.contact.dynamic=Number($('dynamic-friction').value);
    if (![base.contact.static,base.contact.dynamic].every(v=>Number.isFinite(v)&&v>=0&&v<=2)) throw new Error('摩擦系数应在 0 到 2 之间。');
    if (base.contact.dynamic>base.contact.static) throw new Error('动摩擦系数应小于或等于静摩擦系数。');
    const ncpu=positive($('ncpu').value,'计算进程数');
    if (!Number.isInteger(ncpu)) throw new Error('计算进程数应为整数。');
    const payload={label:$('label').value.trim(), base, youngValues:values, profile:$('profile').value,
      ncpu, memory:$('memory').value.trim(), licenseServer:$('license').value.trim()};
    if (!payload.label) throw new Error('请填写分析名称。');
    if (state.parsed) Object.assign(payload, {instruction:state.parsed, parser:state.task?.parser||(state.gpt?.provider==='codex'?'codex_chatgpt':'openai_api')});
    return payload;
  }
  function fileLink(filename, label, scope=state.caseId) {
    const a=node('a',label);
    a.href='/batch-files/'+state.task.id+'/'+scope+'/'+filename;
    a.download=filename;
    return a;
  }
  function renderActions() {
    const task=state.task;
    const running=task?.phase==='运行中';
    const unknown=task?.phase==='需核对中断任务';
    const complete=task?.cases.every(c=>c.phase==='完成');
    $('run').disabled=state.busy || !task || state.dirty || running || unknown || complete;
    $('run').textContent=running?'正在分析…':complete?'求解已完成':task?.cases.some(c=>c.attempt>0)?'继续 / 重试分析':'开始分析';
    $('stop').hidden=!running;
    $('stop').disabled=state.busy;
    $('reextract').hidden=!task?.cases.some(c=>c.id===state.caseId&&c.phase==='完成');
    $('reextract').disabled=state.busy;
    $('open-native-results').hidden=!state.detail?.post_available;
    $('open-native-results').disabled=state.busy;
    $('download-summary').hidden=!task;
    if (task) $('download-summary').href='/batch-files/'+task.id+'/task/summary.csv';
  }
  function statusLabel(task) {
    if (task.phase==='全部完成') return '求解完成';
    if (task.phase==='运行中') return '正在计算';
    if (task.phase==='已生成') return '模型已就绪';
    if (task.phase==='已停止') return '已停止';
    if (task.phase==='需核对中断任务') return '需要检查运行记录';
    return '计算需要处理';
  }
  function renderTask() {
    const task=state.task;
    const imported=task?.template==='imported_keyword_v1';
    const empty=!task&&!state.exampleSelected;
    $('start-actions').hidden=!!task;
    $('model-context').textContent=empty?'等待选择':imported?'导入模型':task?'当前模型':'试块压缩示例';
    $('edit-imported').hidden=imported&&!!state.detail?.source_truncated;
    $('imported-guidance').textContent=state.detail?.source_truncated?'模型较大，请在下方输入指令修改工况。每次计算会保存独立快照。':'每次计算保存独立快照。';
    if(state.page!=='history')$('page-subtitle').textContent=imported?'查看当前模型，输入指令修改工况并提交计算。':task?'查看模型、核对方案并跟踪计算状态。':'导入模型、描述工况，然后查看计算结果。';
    syncNativePreview();
    $('model-empty').hidden=!empty;
    $('model-caption').hidden=empty;
    $('boundary-note').hidden=empty;
    $('instruction-hint').hidden=!empty;
    if(empty){$('model-canvas').hidden=true;$('native-model-preview').hidden=true;$('native-preview-status').hidden=true;}
    const nativePreview=imported && !!state.mesh?.meta?.previewUnavailable && !state.mesh?.nodes?.length;
    $('model-part-control').hidden=!imported||nativePreview||state.view!=='model';
    $('reset-view').hidden=empty||state.view!=='model'||nativePreview;
    $('open-native-model').hidden=!task;
    $('model-view-help').textContent=nativePreview?'LS-PrePost 静态预览 · 可打开完整模型':'拖动旋转 · 滚轮缩放';
    const parts=state.mesh?.meta?.parts||{},signature=(task?.id||'')+JSON.stringify(parts);
    if(signature!==partSignature){
      const previous=$('model-part').value;const all=node('option','全部部件');all.value='*';
      const options=Object.entries(parts).map(([id,name])=>{const option=node('option',id+' · '+name);option.value=id;return option;});
      $('model-part').replaceChildren(all,...options);$('model-part').value=Object.hasOwn(parts,previous)?previous:'*';partSignature=signature;
    }
    if(imported)$('page-title').textContent=task.label;
    $('analysis-form').hidden=false;
    $('manual-conditions').hidden=imported;
    $('imported-setup').hidden=!imported;
    $('setup-title').textContent=imported?'对当前模型下指令':'输入分析指令';
    $('instruction').placeholder=empty?'选择模型后，在这里描述要修改的参数和计算要求。':imported?'例如：运行当前模型，保留已有材料、接触和加载。也可按材料编号、接触编号指定受支持的参数修改。':'例如：上试块弹性模量设为70 GPa，上端向下压缩0.01 mm，运行计算。';
    $('instruction-example').textContent=imported?'填入运行当前模型的指令':empty?'选择试块压缩示例 →':'填入一个压缩计算示例';
    $('boundary-note').textContent=imported?'加载、接触和约束均以导入的 K 文件为准。':'下端固定 · 上端向下压缩 0.01 mm';
    const activeModel=task?.cases.find(c=>c.id===state.caseId)?.parameters.model;
    if(activeModel)$('boundary-note').textContent='下端固定 · 上端横向约束 · '+(activeModel.loadMode==='force'?'向下总力 '+activeModel.force+' N':'向下压缩 '+activeModel.compression+' mm');
    $('legend-upper').hidden=imported;
    $('legend-lower').textContent=imported?'部件按颜色区分':'下试块';
    renderActions();
    if (!task) {
      $('technical').hidden=true;renderKeywordPlan($('task-keyword-plan'),null);
      $('review-title').textContent='核对分析方案';
      $('task-state').textContent='等待生成模型';
      $('task-state').className='state';
      $('review-body').replaceChildren(node('p','先填写左侧条件并生成模型，再核对材料与接触设置。','helper'));
      notify('');
      return;
    }
    $('review-title').textContent=task.label;
    $('task-state').textContent=statusLabel(task);
    $('task-state').className='state'+(task.phase==='运行中'?' running':task.cases.some(c=>c.phase==='失败'||c.phase==='状态未知')?' error':'');
    const selected=task.cases.find(c=>c.id===state.caseId)||task.cases[0];
    const p=selected.parameters;
    const grid=node('div',undefined,'review-grid');
    if(!imported) {
    for (const [label,value] of [['下试块弹性模量',(p.materials[0].young/1000)+' GPa'],['上试块弹性模量',(p.materials[1].young/1000)+' GPa'],['接触摩擦','静摩擦 '+p.contact.static+' / 动摩擦 '+p.contact.dynamic],['分析数量',task.cases.length+' 组']]) {
      const item=node('div',undefined,'review-item'); item.append(node('span',label),node('strong',value)); grid.append(item);
    }
    } else {
      for(const [label,value] of [['节点',p.counts.nodes],['单元',p.counts.elements],['方案数量',task.cases.length],['MPI 进程数',task.settings.ncpu]]) {
        const item=node('div',undefined,'review-item');item.append(node('span',label),node('strong',String(value)));grid.append(item);
      }
    }
    const body=$('review-body'); body.replaceChildren(grid);
    if(p.model){
      for(const [label,value] of [['模型尺寸',p.model.width+' × '+p.model.depth+' × '+(p.model.lowerHeight+p.model.upperHeight)+' mm'],['实体单元',String(2*p.model.divisions**3)]]){
        const item=node('div',undefined,'review-item');item.append(node('span',label),node('strong',value));grid.append(item);
      }
    }
    const completed=task.cases.filter(c=>c.phase==='完成').length;
    const context=node('p',state.dirty?'左侧条件已修改，请重新生成模型后开始分析。':'下端固定，上端压缩 0.01 mm。已完成 '+completed+' / '+task.cases.length+' 组。','review-context'); body.append(context);
    if(imported)context.textContent='按导入文件的模型与单位计算。已完成 '+completed+' / '+task.cases.length+' 组。';
    else if(p.model)context.textContent=$('boundary-note').textContent+'。已完成 '+completed+' / '+task.cases.length+' 组。';
    if (task.cases.length>1) {
      const list=node('div',undefined,'case-list');
      task.cases.forEach((c,i)=>{
        const row=node('div',undefined,'case-row');
        const caseLabel=imported?'方案 '+(i+1)+(c.parameters.scan_young===null?'':' · E='+c.parameters.scan_young):'方案 '+(i+1)+' · '+(c.parameters.materials[1].young/1000)+' GPa';
        const button=node('button',caseLabel,'case-button'+(c.id===state.caseId?' selected':''));
        button.onclick=()=>selectCase(c.id);
        row.append(button,node('span',c.phase,'case-progress'),node('span',c.attempt?'已提交':'待提交','case-progress'));
        list.append(row);
      }); body.append(list);
    }
    const failed=task.cases.find(c=>c.message==='许可签出失败');
    if (failed) notify('当前 LS-DYNA 授权不可用，计算未能继续。生成的模型已保存，请由软件管理员完成配置后重新提交。',true);
    else if (task.phase==='需核对中断任务') notify('上一次运行意外中断，需要核对原求解进程后继续。任务记录和文件已保留。',true);
    else if (task.cases.some(c=>c.message==='MPI 启动失败')) notify('计算服务未能启动。模型已保存，可在管理员设置中检查运行环境。',true);
    else if (task.cases.some(c=>c.phase==='失败')) notify('部分方案计算未完成，可展开技术记录查看原因。',true);
    else if (task.phase==='运行中') notify('正在按方案依次计算。你可以离开当前页面，稍后从任务记录查看进度。');
    else if (task.phase==='全部完成') notify(task.cases.some(c=>c.result_summary?.quality==='review_required')?'求解已结束，结果存在需要复核的项目，请查看“结果曲线”中的检查提示。':'全部方案求解完成。切到“结果曲线”查看数据；工程验证状态请以结果检查为准。');
    else if (task.phase==='已停止') notify('分析已停止，已有结果和记录已保存。点击“继续 / 重试分析”可续算。');
    else notify('');
    $('technical').hidden=!state.detail;
    renderDetail();
  }
  function renderKeywordPlan(container,plan) {
    container.replaceChildren();container.hidden=!plan?.changes?.length;
    if(container.hidden)return;
    const labels={density:'密度',young:'弹性模量 E',poisson:'泊松比',shear:'剪切模量 G',static:'静摩擦系数',dynamic:'动摩擦系数',vx:'VX',vy:'VY',vz:'VZ',fix_x:'X 平动约束',fix_y:'Y 平动约束',fix_z:'Z 平动约束',endtime:'终止时间 ENDTIM'};
    container.append(node('h3','本次实际字段修改'),node('p','数值使用 K 文件原单位。以下记录对应已写入文件的数值。','helper'));
    const table=node('table'),head=node('tr');
    ['关键字 / 行号','修改对象','字段','修改前 → 修改后'].forEach(label=>head.append(node('th',label)));
    const thead=node('thead');thead.append(head);table.append(thead);const body=node('tbody');
    for(const change of plan.changes)for(const field of change.fields){
      const row=node('tr'),kind={material:'材料',contact:'接触',velocity:'部件',boundary:'节点集合',control:'计算控制'}[change.kind]||'对象';
      row.append(node('td',change.keyword+' / 第 '+change.line+' 行'),node('td',kind+(change.target===null?'（未编号）':' '+change.target)),
        node('td',labels[field.field]||field.field),node('td',String(field.before)+' → '+String(field.after)));body.append(row);
    }
    table.append(body);container.append(table);
  }
  function renderDetail() {
    const d=state.detail;
    renderKeywordPlan($('task-keyword-plan'),null);
    if (!d || d.task_id!==state.task?.id || d.case.id!==state.caseId) return;
    renderKeywordPlan($('task-keyword-plan'),d.keywordPlan);
    $('source').textContent=d.source;
    $('edit-current-deck').disabled=!!d.source_truncated;$('edit-imported').disabled=!!d.source_truncated;
    $('log').textContent=d.log||'此方案尚未产生求解日志。';
    $('technical-links').replaceChildren(fileLink('compression.k','下载模型文件'));
    if (d.case.run) $('technical-links').append(fileLink('console.log','下载求解日志'));
    if(d.case.static_quality)$('technical-links').append(fileLink('l0.json','静态检查报告'));
    if(d.case.static_adjudication)$('technical-links').append(fileLink('l0-adjudication.json','静态检查误报核对'));
    if(d.case.initialization_quality)$('technical-links').append(fileLink('initialization-quality.json','初始化试算检查'));
    if(d.case.solver_quality)$('technical-links').append(fileLink('solver-quality.json','完整求解数值检查'));
    if(state.task.template==='imported_keyword_v1')$('technical-links').append(fileLink('original.k','下载原始输入'),fileLink('changes.diff','下载修改差异'));
    const pairs=d.curves?.force_displacement||[];
    const energyAvailable=(d.curves?.energy?.time||[]).length>1;
    const valid=pairs.length>1||energyAvailable;
    $('results-empty').hidden=valid;
    $('results-content').hidden=!valid;
    if (valid) {
      if(pairs.length<2&&energyAvailable)$('result-chart').value='energy';
      const quality=d.curves.quality;
      $('result-quality').textContent=quality?.title||'数据已读取，尚待工程验证。';
      $('result-quality').classList.toggle('warning',quality?.status==='review_required');
      const metrics=d.curves.metrics||{};
      $('result-metrics').replaceChildren();
      for(const [label,value,unit] of [['最终压缩位移',metrics.final_compression_mm,'mm'],['峰值接触合力',metrics.peak_contact_force_N,'N'],['末帧动能 / 内能',metrics.final_kinetic_internal_ratio,'']]) {
        const item=node('div',undefined,'review-item');
        item.append(node('span',label),node('strong',value===null||value===undefined?'暂无数据':Number(value).toPrecision(4)+' '+unit));
        $('result-metrics').append(item);
      }
      $('quality-checks').replaceChildren(...(quality?.checks||[]).map(c=>node('li',c.message)));
      if(d.case.static_quality){const q=d.case.static_quality;$('quality-checks').append(node('li','静态检查：'+q.verdict+'；警告 '+(q.warnings||[]).length+' 条。'+(d.case.static_adjudication?'已对已知固定列格式误报逐项核对。':'')+'详见技术记录。'));}
      if(d.case.initialization_quality){const q=d.case.initialization_quality;$('quality-checks').append(node('li','初始化试算：'+q.verdict+'；警告 '+q.warning_count+' 条。详见技术记录。'));}
      if(d.case.solver_quality){const q=d.case.solver_quality;$('quality-checks').append(node('li','完整求解数值检查：'+q.verdict+'；警告 '+q.warning_count+' 条；缺失数据 '+(q.data_missing||[]).length+' 项。详见技术记录。'));}
      $('result-sources').textContent='数据来源：'+Object.values(d.curves.sources||{}).join('；')+(d.curves.unit_conversion?'；'+d.curves.unit_conversion:'');
      $('result-downloads').replaceChildren(fileLink('force-displacement.csv','下载曲线数据'),fileLink('curves.json','下载完整数据'));
      if(d.curves.extraction_version>=2)$('result-downloads').append(fileLink('report.html','下载分析报告'));
      drawResultChart();
    } else {
      const error=d.case.phase==='失败'||d.case.phase==='状态未知';
      $('results-empty').querySelector('h3').textContent=error?'这次分析尚未得到结果':d.case.phase==='运行中'?'正在计算，请稍候':'计算完成后，在这里查看结果';
      $('results-empty').querySelector('p').textContent=error?'请先处理运行状态中显示的问题，模型和记录已保留。':d.case.phase==='完成'?'求解已结束，但所需位移或接触力数据不足，可查看技术记录。':'模型生成后，点击下方“开始分析”。';
    }
    drawModel();
  }
  async function selectCase(id) {
    if (!state.task) return;
    state.caseId=id; state.detail=null;
    const epoch=++state.epoch, taskId=state.task.id;
    try {
      const d=await api('/api/batches/'+taskId+'/'+id);
      if (epoch!==state.epoch) return;
      state.detail=d; state.mesh=d.mesh; renderTask();if(state.view==='3d')showThree();
    } catch(e) { notify(e.message,true); }
  }
  async function openTask(id, fill=true) {
    const epoch=++state.epoch;
    try {
      const task=await api('/api/batches/'+id);
      const d=await api('/api/batches/'+id+'/'+task.cases[0].id);
      if (epoch!==state.epoch) return;
      await api('/api/batches/select',{id});
      if (epoch!==state.epoch) return;
      if(state.exampleInstructionInserted){$('instruction').value='';state.exampleInstructionInserted=false;}
      state.task=task; state.caseId=task.cases[0].id; state.detail=d; state.mesh=d.mesh; state.dirty=false;
      if(task.template==='imported_keyword_v1')$('page-title').textContent=task.label;
      if (fill&&task.template!=='imported_keyword_v1') fillForm({label:task.label,base:task.cases[0].parameters,youngValues:task.cases.map(c=>c.parameters.materials[1].young),...task.settings});
      $('history').hidden=true; $('workspace').hidden=false; state.page='new';
      $('nav-new').classList.add('selected'); $('nav-history').classList.remove('selected');
      $('nav-new').setAttribute('aria-current','page'); $('nav-history').removeAttribute('aria-current');
      $('page-title').textContent=task.template==='imported_keyword_v1'?task.label:'试块压缩分析';
      renderTask();setBusy(state.busy);if(state.view==='3d')showThree();
    } catch(e) { notify(e.message,true); }
  }
  $('analysis-form').noValidate=true;
  $('lower-material').onchange=()=>chooseMaterial('lower',0);
  $('upper-material').onchange=()=>chooseMaterial('upper',1);
  $('analysis-form').addEventListener('input',event=>{
    if(event.target.id==='instruction'){state.exampleInstructionInserted=false;return;}
    if(event.target.id==='instruction-auto-run')return;
    syncLoading();
    if (event.target.id.endsWith('-material')) return;
    ['lower','upper'].forEach((key,i)=>{
      if (event.target.id===key || event.target.id.startsWith('material-'+i+'-')) {
        $(key+'-material').value='custom';
        $(key+'-field').hidden=false;
      }
    });
    state.dirty=true; state.parsed=null;
    $('form-feedback').textContent=state.task?'条件已修改，点击“生成模型”创建新版本。':'模型尺寸为 10 × 10 × 20 mm，下端固定，上端压缩 0.01 mm。';
    renderTask();
  });
  $('mode-single').onclick=()=>{setMode('single'); state.dirty=true; state.parsed=null; renderTask();};
  $('mode-compare').onclick=()=>{setMode('compare'); state.dirty=true; state.parsed=null; renderTask();};
  $('analysis-form').onsubmit=async event=>{
    event.preventDefault(); if (state.busy) return;
    if(!state.task&&!state.exampleSelected){$('form-feedback').textContent='请先选择模型。';return;}
    if(state.task?.template==='imported_keyword_v1')return $('parse-instruction').onclick();
    setBusy(true);
    $('form-feedback').textContent='正在生成模型，请稍候…';
    try {
      const payload=collect();
      await api('/api/batches/preview',payload);
      const task=await api('/api/batches/create',payload);
      await openTask(task.id,false);
      $('form-feedback').textContent='模型已生成。请核对右侧方案后开始分析。';
      setView('model');
    } catch(e) { $('form-feedback').textContent=e.message; }
    finally {setBusy(false);}
  };
  $('parse-instruction').onclick=async()=>{
    if(!state.task&&!state.exampleSelected){$('instruction-hint').hidden=false;return;}
    if(!state.gpt?.configured){$('open-settings').click();return;}
    if (state.busy) return; setBusy(true);
    $('form-feedback').textContent='正在整理需求，请稍候…';
    try {
      const payload=state.task?.template==='imported_keyword_v1'?
        {target:{taskId:state.task.id,caseId:state.caseId,sha256:state.detail.case.sha256}}:collect();
      const text=$('instruction').value.trim();
      if (!text) throw new Error('请先填写分析需求。');
      const pending=await api('/api/instructions',{...payload,instruction:text,autoRun:$('instruction-auto-run').checked,requestId:crypto.randomUUID()});
      let command=pending;
      for(let i=0;i<160;i++){
        $('command-status').hidden=false;$('command-status').classList.remove('error');$('command-status').textContent=command.message;
        if(['generated','submitted','error'].includes(command.status))break;
        await new Promise(resolve=>setTimeout(resolve,800));
        command=await api('/api/instructions/'+pending.id);
      }
      if(command.task_id){await openTask(command.task_id,true);state.parsed=text;state.showCommandResults=command.status==='submitted';setView('model');}
      if(command.status==='error')throw Error(command.message);
      if(!['generated','submitted'].includes(command.status))throw Error('指令仍在处理，请稍后从任务记录核对状态，避免重复提交。');
      $('command-status').textContent=command.message;
      $('form-feedback').textContent=command.message;
    } catch(e) { $('form-feedback').textContent=e.message;$('command-status').hidden=false;$('command-status').classList.add('error');$('command-status').textContent=e.message; }
    finally {setBusy(false);}
  };
  $('run').onclick=async()=>{
    if (state.busy || !state.task || state.dirty) return;
    setBusy(true);
    try {
      const mode=state.task.cases.some(c=>c.attempt>0)?'retry':'resume';
      const result=await api('/api/batches/start',{id:state.task.id,mode});
      notify(result.message); await refreshTask();
    } catch(e) {notify(e.message,true);}
    finally {setBusy(false);}
  };
  function selectCompressionExample(){
    if(state.task)return;
    state.exampleSelected=true;state.mesh=state.templateMesh;renderTask();setBusy(state.busy);setView('model');
  }
  $('manual-conditions').addEventListener('toggle',()=>{if($('manual-conditions').open&&!state.task&&!state.exampleSelected)selectCompressionExample();});
  $('instruction-example').onclick=()=>{
    if(!state.task&&!state.exampleSelected)selectCompressionExample();
    $('instruction').value=state.task?.template==='imported_keyword_v1'?'运行当前模型，保留已有材料和接触参数。':'上试块弹性模量设为70 GPa，上端向下压缩0.01 mm，运行计算。';
    state.exampleInstructionInserted=true;
    $('instruction').focus();
  };
  $('stop').onclick=async()=>{
    if (!state.task || state.busy) return; setBusy(true);
    try {const result=await api('/api/batches/stop',{id:state.task.id}); notify(result.message);}
    catch(e) {notify(e.message,true);}
    finally {setBusy(false);}
  };
  async function refreshTask() {
    if (!state.task) return;
    const taskId=state.task.id, caseId=state.caseId, epoch=state.epoch;
    const task=await api('/api/batches/'+taskId);
    const detail=await api('/api/batches/'+taskId+'/'+caseId);
    if (epoch!==state.epoch || state.task?.id!==taskId) return;
    state.task=task; state.detail=detail; state.mesh=detail.mesh; renderTask();
    if(state.showCommandResults&&task.phase==='全部完成'){state.showCommandResults=false;setView('results');}
  }
  function renderHistory() {
    const list=$('history-list'); list.replaceChildren();
    $('history-empty').hidden=state.tasks.length>0;
    $('history-empty').textContent='还没有分析记录。新建分析后，模型与运行记录会保存在这里。';
    state.tasks.forEach(t=>{
      const button=node('button',undefined,'history-row');
      const title=node('div'); title.append(node('strong',t.label),node('small',new Intl.DateTimeFormat('zh-CN',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Shanghai'}).format(new Date(t.updated))));
      button.append(title,node('span',t.phase+'　→'));
      button.onclick=()=>openTask(t.id); list.append(button);
    });
  }
  $('nav-history').onclick=async()=>{
    state.page='history'; $('history').hidden=false; $('workspace').hidden=true;
    $('nav-history').classList.add('selected'); $('nav-new').classList.remove('selected');
    $('nav-history').setAttribute('aria-current','page'); $('nav-new').removeAttribute('aria-current');
    $('page-title').textContent='任务记录';
    $('page-subtitle').textContent='查看已有模型、计算进度与结果。';
    try {state.tasks=await api('/api/batches'); renderHistory();}
    catch(e) {$('history-empty').textContent=e.message;}
  };
  $('nav-new').onclick=()=>{
    state.epoch++; state.task=null; state.detail=null; state.caseId=''; state.dirty=true; state.page='new';
    if(state.exampleInstructionInserted){$('instruction').value='';state.exampleInstructionInserted=false;}
    state.exampleSelected=false;state.mesh=null;
    $('workspace').hidden=false; $('history').hidden=true;
    $('nav-new').classList.add('selected'); $('nav-history').classList.remove('selected');
    $('nav-new').setAttribute('aria-current','page'); $('nav-history').removeAttribute('aria-current');
    $('page-title').textContent='新建分析';
    $('form-feedback').textContent='填写条件并生成模型，再核对方案。';
    renderTask(); setBusy(state.busy);setView('model'); drawModel();
  };
  $('quick-import').onclick=()=>$('nav-import').click();
  $('quick-history').onclick=()=>$('nav-history').onclick();
  function setView(view) {
    state.view=view;
    $('model-pane').hidden=view!=='model'; $('three-pane').hidden=view!=='3d';$('results-pane').hidden=view!=='results'; $('reset-view').hidden=view!=='model'||(!state.task&&!state.exampleSelected)||!!(state.task?.template==='imported_keyword_v1'&&state.mesh?.meta?.previewUnavailable&&!state.mesh?.nodes?.length);
    $('model-part-control').hidden=view!=='model'||state.task?.template!=='imported_keyword_v1'||!!state.mesh?.meta?.previewUnavailable;
    for (const v of ['model','3d','results']) {
      $('view-'+v).classList.toggle('selected',v===view); $('view-'+v).setAttribute('aria-pressed',String(v===view));
    }
    if (view==='model') drawModel();
    else if(view==='3d')showThree();
    else if (state.detail) renderDetail();
    else {
      $('results-empty').hidden=false; $('results-content').hidden=true;
      $('results-empty').querySelector('h3').textContent='计算完成后，在这里查看结果';
      $('results-empty').querySelector('p').textContent='模型生成后，点击下方“开始分析”。';
    }
    if(view!=='3d'&&threeViewer)threeViewer.stop();
  }
  function showThree(){
    if(!state.task){$('three-status').textContent='请先导入模型或选择已有任务。';return;}
    try{if(!threeViewer)threeViewer=new window.Workbench3D();threeViewer.open(state.task,state.caseId,state.detail?.viewerUnits);}
    catch(e){$('three-status').textContent=e.message;}
  }
  $('view-model').onclick=()=>setView('model'); $('view-3d').onclick=()=>setView('3d');$('view-results').onclick=()=>setView('results');
  $('result-chart').onchange=()=>drawResultChart();
  $('open-native-model').onclick=async()=>{
    if(!state.task)return;
    try{const result=await api('/api/batches/open',{id:state.task.id,case:state.caseId,kind:'model'});notify(result.message);}
    catch(e){notify(e.message,true);}
  };
  $('open-native-results').onclick=async()=>{
    if(state.busy||!state.task)return;
    setBusy(true);
    try{const result=await api('/api/batches/open',{id:state.task.id,case:state.caseId,kind:'results'});notify(result.message);}
    catch(e){notify(e.message,true);}finally{setBusy(false);}
  };
  $('reextract').onclick=async()=>{
    if(state.busy||!state.task)return;
    setBusy(true);
    try {
      await api('/api/batches/extract',{id:state.task.id,case:state.caseId});
      await refreshTask();
    } catch(e) {notify(e.message,true);}
    finally {setBusy(false);}
  };
  function canvasContext(id) {
    const c=$(id), rect=c.getBoundingClientRect(), ratio=Math.min(devicePixelRatio||1,2);
    if (!rect.width || !rect.height) return null;
    c.width=Math.round(rect.width*ratio); c.height=Math.round(rect.height*ratio);
    const ctx=c.getContext('2d'); ctx.scale(ratio,ratio);
    return {ctx,w:rect.width,h:rect.height};
  }
  function syncNativePreview() {
    const image=$('native-model-preview'), status=$('native-preview-status');
    const use=state.task?.template==='imported_keyword_v1' && state.caseId &&
      !!state.mesh?.meta?.previewUnavailable && !state.mesh?.nodes?.length;
    if(!use){nativePreviewKey='';image.hidden=true;status.hidden=true;$('model-canvas').hidden=false;return;}
    const selected=state.task.cases.find(c=>c.id===state.caseId);
    const key=state.task.id+'/'+state.caseId+'/'+(selected?.sha256||'');
    if(nativePreviewKey===key)return;
    nativePreviewKey=key;image.hidden=true;$('model-canvas').hidden=true;
    status.hidden=false;status.textContent='正在使用 LS-PrePost 生成模型预览，请稍候…';
    image.onload=()=>{if(nativePreviewKey!==key)return;image.hidden=false;status.hidden=true;};
    image.onerror=()=>{if(nativePreviewKey!==key)return;image.hidden=true;status.hidden=false;status.textContent='预览生成失败，请点击“在 LS-PrePost 中打开”查看模型。';};
    image.src='/api/batches/'+state.task.id+'/'+state.caseId+'/model-preview.png';
  }
  function drawModel() {
    const drawing=canvasContext('model-canvas'); if (!drawing) return;
    const {ctx,w,h}=drawing, mesh=state.mesh;
    if (!mesh) {ctx.fillStyle='#6c818e';ctx.textAlign='center';ctx.font='14px sans-serif';ctx.fillText('正在加载模型…',w/2,h/2);return;}
    const imported=state.task?.template==='imported_keyword_v1';
    const parametric=!!mesh.meta?.model;
    if(!mesh.nodes.length){ctx.fillStyle='#6c818e';ctx.textAlign='center';ctx.font='14px sans-serif';ctx.fillText(mesh.meta?.previewUnavailable||'没有可显示的网格。',w/2,h/2);return;}
    const selected=imported?$('model-part').value:'*';
    const visible=selected&&selected!=='*'?mesh.shells.filter(f=>String(f[0])===selected):mesh.shells;
    const points=selected&&selected!=='*'?Array.from(new Set(visible.flatMap(f=>f.slice(1)))).map(i=>mesh.nodes[i]):mesh.nodes;
    if(!points.length)return;
    const bounds=points.reduce((box,p)=>{for(let j=0;j<3;j++){box[0][j]=Math.min(box[0][j],p[j]);box[1][j]=Math.max(box[1][j],p[j]);}return box;},[[Infinity,Infinity,Infinity],[-Infinity,-Infinity,-Infinity]]);
    const center=imported||parametric?bounds[0].map((v,i)=>(v+bounds[1][i])/2):[5,5,10];
    const size=Math.max(...bounds[0].map((v,i)=>bounds[1][i]-v),1e-9);
    const scale=(imported||parametric?Math.min(w/(size*2.2),h/(size*1.7)):Math.min(w/55,h/39))*camera.zoom;
    const ct=Math.cos(camera.theta),st=Math.sin(camera.theta),cp=Math.cos(camera.phi),sp=Math.sin(camera.phi);
    function project(p) {
      const x=p[0]-center[0],y=p[1]-center[1],z=p[2]-center[2];
      const a=ct*x-st*y;
      const b=st*x+ct*y;
      return {x:w/2+a*scale,y:h*.51-(z*cp-b*sp)*scale,depth:b*cp+z*sp};
    }
    ctx.strokeStyle='#dfe8e9';ctx.lineWidth=1;
    for (let j=-2;!imported&&j<=2;j++) {
      const a=project([-10+j*10,-12,0]),b=project([-10+j*10,32,0]); ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.stroke();
      const c=project([-12,-10+j*10,0]),d=project([32,-10+j*10,0]);ctx.beginPath();ctx.moveTo(c.x,c.y);ctx.lineTo(d.x,d.y);ctx.stroke();
    }
    const projected=mesh.nodes.map(project);
    const faces=visible.map(face=>({part:face[0],points:face.slice(1).map(i=>projected[i])}));
    faces.sort((a,b)=>a.points.reduce((s,p)=>s+p.depth,0)-b.points.reduce((s,p)=>s+p.depth,0));
    faces.forEach(face=>{
      ctx.beginPath();face.points.forEach((p,i)=>i?ctx.lineTo(p.x,p.y):ctx.moveTo(p.x,p.y));ctx.closePath();
      ctx.fillStyle=imported?['#8ba2b3','#65aa9e','#b7a386','#9c96b7'][Math.abs(face.part-1)%4]:face.part===1?'#8ba2b3':'#65aa9e';ctx.fill();
      if(!imported||faces.length<5000){ctx.strokeStyle='#4a6b82';ctx.lineWidth=.6;ctx.stroke();}
    });
    if(imported)return;
    const top=project([center[0],center[1],bounds[1][2]]);
    ctx.strokeStyle='#17685c';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(top.x,top.y-45);ctx.lineTo(top.x,top.y-8);ctx.lineTo(top.x-4,top.y-15);ctx.moveTo(top.x,top.y-8);ctx.lineTo(top.x+4,top.y-15);ctx.stroke();
    const bottom=project([center[0],center[1],bounds[0][2]]);ctx.fillStyle='#526d7c';ctx.textAlign='center';ctx.font='12px sans-serif';ctx.fillText('固定端',bottom.x,bottom.y+27);
  }
  function drawResultChart() {
    const data=state.detail?.curves;
    if(!data)return;
    const mode=$('result-chart').value||'force';
    const energy=data.energy||{};
    const series=mode==='energy'?['kinetic','internal'].map((key,i)=>({
      label:i===0?'动能':'内能',color:i===0?'#b76624':'#126b5f',
      points:(energy.time||[]).map((t,j)=>[t,energy[key]?.[j]]).filter(p=>p.every(Number.isFinite))
    })):[{label:'从面接触合力',color:'#126b5f',points:(data.force_displacement||[]).map(p=>[p[1],p[2]])}];
    $('chart-title').textContent=mode==='energy'?'动能与内能历程':'接触力与压缩位移';
    $('curve-note').textContent=mode==='energy'?'能量来自实际 LS-DYNA 输出，单位 N mm。曲线用于复核响应，不能单独证明模型有效。':'位移取自节点 '+(data.node??'未设置')+' 的 '+(data.settings?.axis||'z').toUpperCase()+' 向输出并取负；接触力为界面 '+(data.settings?.contact??1)+' 从面的三向合力大小。';
    const drawing=canvasContext('curve-canvas');if (!drawing)return;
    const {ctx,w,h}=drawing, left=62,right=22,top=42,bottom=42;
    const points=series.flatMap(s=>s.points);
    if(!points.length){ctx.fillStyle='#657d88';ctx.font='14px sans-serif';ctx.fillText('本次输出没有可用的该类曲线。',left,h/2);return;}
    const xmin=Math.min(...points.map(p=>p[0]),0), xmax=Math.max(...points.map(p=>p[0]),0);
    const xspan=xmax-xmin||.01;
    const ymin=Math.min(...points.map(p=>p[1]),0), ymax=Math.max(...points.map(p=>p[1]),0);
    const span=ymax-ymin||1;
    ctx.font='11px sans-serif';ctx.lineWidth=1;
    for (let i=0;i<=4;i++) {
      const y=top+(h-top-bottom)*i/4;
      ctx.strokeStyle='#e2eaed';ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(w-right,y);ctx.stroke();
      ctx.fillStyle='#657d88';ctx.textAlign='right';ctx.fillText((ymin+span*(1-i/4)).toPrecision(3),left-10,y+4);
    }
    ctx.strokeStyle='#8c9da4';ctx.beginPath();ctx.moveTo(left,top);ctx.lineTo(left,h-bottom);ctx.lineTo(w-right,h-bottom);ctx.stroke();
    ctx.fillStyle='#657d88';ctx.textAlign='left';ctx.fillText(mode==='energy'?'能量（N mm）':'接触合力（N）',6,12);ctx.textAlign='right';ctx.fillText(mode==='energy'?'时间（s）':'压缩位移（mm）',w-right,h-7);
    ctx.textAlign='center';for(let i=0;i<=4;i++)ctx.fillText((xmin+xspan*i/4).toPrecision(3),left+(w-left-right)*i/4,h-bottom+20);
    series.forEach((s,index)=>{
      ctx.fillStyle=s.color;ctx.textAlign='left';ctx.fillText(s.label,left+index*90,29);
      ctx.strokeStyle=s.color;ctx.lineWidth=2.5;ctx.beginPath();
      s.points.forEach((p,i)=>{const x=left+(p[0]-xmin)/xspan*(w-left-right),y=h-bottom-(p[1]-ymin)/span*(h-top-bottom);if(i)ctx.lineTo(x,y);else ctx.moveTo(x,y);});ctx.stroke();
    });
  }
  const canvas=$('model-canvas');let pointer=null;
  canvas.onpointerdown=e=>{pointer={x:e.clientX,y:e.clientY};canvas.setPointerCapture(e.pointerId);};
  canvas.onpointermove=e=>{if(!pointer)return;camera.theta+=(e.clientX-pointer.x)*.008;camera.phi=Math.max(-.8,Math.min(.8,camera.phi+(e.clientY-pointer.y)*.006));pointer={x:e.clientX,y:e.clientY};drawModel();};
  canvas.onpointerup=canvas.onpointercancel=()=>{pointer=null;};
  canvas.addEventListener('wheel',e=>{e.preventDefault();camera.zoom=Math.max(.6,Math.min(1.7,camera.zoom*(e.deltaY>0?.94:1.06)));drawModel();},{passive:false});
  $('reset-view').onclick=()=>{camera.theta=-.68;camera.phi=.38;camera.zoom=1;drawModel();};
  $('model-part').onchange=()=>{camera.zoom=1;drawModel();};
  new ResizeObserver(()=>{drawModel();if(state.view==='results'&&state.detail?.curves)drawResultChart();}).observe($('model-card')||$('model-pane'));
  async function poll() {
    if (!state.polling && location.protocol==='http:') {
      state.polling=true;
      try {
        state.tasks=await api('/api/batches');
        if (state.page==='history') renderHistory();
        if (state.task && !state.busy) await refreshTask();
      } catch(e) {if(state.task)notify('暂时无法更新状态，请确认本机工作台仍在运行。',true);}
      finally {state.polling=false;}
    }
    setTimeout(poll,2000);
  }
  async function initialize() {
    setBusy(true); renderTask();
    if (location.protocol!=='http:') {
      $('connection-error').hidden=false;
      $('connection-error').textContent='请双击项目文件夹里的“启动仿真工作台.cmd”打开此页面，以便保存模型和提交分析。';
      $('gpt-status').textContent='文字解析服务尚未连接。';setBusy(false);return;
    }
    try {
      const info=await api('/api/workbench/info');
      if(info.apiVersion!==4||info.parserRevision!==17)throw Error('后台仍在使用旧代码。请关闭当前页面，重新双击“启动仿真工作台.cmd”，使用新打开的页面。');
      const [base,template,config]=await Promise.all([api('/api/compression'),api('/api/workbench/template'),api('/api/batches/config')]);
      state.mesh=null;state.templateMesh=template.mesh;state.gpt=config;
      const draft=JSON.parse(JSON.stringify(base.values));
      Object.assign(modelDefaults,template.defaults||{});draft.model={...modelDefaults};
      [materialExamples.steel,materialExamples.aluminum].forEach((example,i)=>{
        Object.assign(draft.materials[i],{young:example.young*1000,density:example.rho*1e-12,poisson:example.poisson});
      });
      fillForm({label:'试块压缩分析',base:draft,youngValues:[draft.materials[1].young],licenseServer:base.licenseServer});
      $('gpt-status').textContent=config.configured?'描述需求后，将先整理为参数供你核对。':'文字解析服务尚未连接，可直接填写材料参数。连接设置由管理员完成。';
      syncGpt(config);drawModel();poll();
    } catch(e) {
      $('connection-error').hidden=false;$('connection-error').textContent='分析服务未能连接。请重新打开“启动仿真工作台.cmd”。';
      $('form-feedback').textContent=e.message;
    } finally {
      setBusy(false);
      const destination=location.hash.slice(1);
      const target={import:'nav-import',history:'nav-history',settings:'open-settings'}[destination];
      if(target){history.replaceState(null,'',location.pathname+location.search);$(target).click();}
    }
  }
  function syncGpt(config) {
    state.gpt=config;
    $('parse-instruction').textContent=config.configured?'执行指令':'连接 GPT';
    $('gpt-status').textContent=config.configured?(config.provider==='codex'?'使用本机 Codex 的 ChatGPT 登录 · '+(config.model||'当前默认模型'):'使用已配置的 OpenAI API · '+config.model):'请在连接设置中选择本机 Codex 登录，或填写 API 连接。';
  }
  window.addEventListener('gpt-settings-changed',event=>{syncGpt(event.detail);setBusy(state.busy);});
  window.addEventListener('workbench-task-created',event=>openTask(event.detail.id));
  function editCurrent() {
    if(!state.detail||!state.task)return;
    window.dispatchEvent(new CustomEvent('workbench-edit-deck',{detail:{text:state.detail.source,label:state.task.label,
      post:state.detail.case.post||state.task.post||{},knownUnits:true,unitSystem:state.task.units?.length==='m'?'m-kg-s':'mm-N-s-t'}}));
  }
  $('edit-imported').onclick=editCurrent;
  $('edit-current-deck').onclick=editCurrent;
  initialize();
})();
