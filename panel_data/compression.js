window.CompressionWorkbench=function CompressionWorkbench(){
 const h=React.createElement;
 const [saved,setSaved]=React.useState(null),[draft,setDraft]=React.useState(null);
 const [msg,setMsg]=React.useState(''),[busy,setBusy]=React.useState(false);
 const [licenseServer,setLicenseServer]=React.useState('');
 const [licenseCheck,setLicenseCheck]=React.useState(null);
 const [profile,setProfile]=React.useState('msmpi');
 const [job,setJob]=React.useState(()=>sessionStorage.getItem('compression-job')||''),[info,setInfo]=React.useState(null);
 const local=location.protocol==='http:'&&location.hostname==='127.0.0.1';
 const dirty=!!saved&&JSON.stringify(saved.values)!==JSON.stringify(draft);
 async function api(path,body){
   const response=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'});
   const data=await response.json();if(!response.ok)throw Error(data.error||response.statusText);return data;
 }
 function load(s){setSaved(s);setDraft(s.values)}
 React.useEffect(()=>{if(local)api('/api/compression').then(s=>{load(s);setLicenseServer(s.licenseServer||'');setJob(s.latestJob||'')}).catch(e=>setMsg(e.message))},[]);
 React.useEffect(()=>{
   if(!local||!job)return;let alive=true, timer;
   async function poll(){try{const d=await api('/api/job/'+encodeURIComponent(job));if(alive){setInfo(d);if(d.phase==='运行中')timer=setTimeout(poll,1000)}}catch(e){if(alive)setMsg(e.message)}}
   poll();return ()=>{alive=false;clearTimeout(timer)};
 },[job]);
 async function action(run){
   if(busy||!saved)return;setBusy(true);
   try{
     const s=dirty?await api('/api/save',{values:draft,revision:saved.revision}):await api('/api/compression');
     if(!dirty&&s.revision!==saved.revision){load(s);throw Error('文件已由其他窗口更新。请核对新版本后再提交。')}
     load(s);setMsg('已写回并从磁盘回读 K 文件 · '+s.revision.slice(0,12));
     if(run){await api('/api/license/save',{server:licenseServer});const d=await api('/api/submit',{revision:s.revision,licenseServer,engine:run,profile});setInfo(null);sessionStorage.setItem('compression-job',d.job);setJob(d.job)}
   }catch(e){setMsg(e.message)}finally{setBusy(false)}
 }
 function num(label,v,update){return h('label',{key:label},label,h('input',{type:'number',step:'any',value:v,onChange:e=>update(e.target.value===''?'':Number(e.target.value))}))}
 function material(i,key,v){setDraft(prev=>({...prev,materials:prev.materials.map((m,j)=>i===j?{...m,[key]:v}:m)}))}
 function contact(change){setDraft(prev=>({...prev,contact:{...prev.contact,...change}}))}
 async function checkLicense(){
   if(busy)return;setBusy(true);setMsg('正在查询许可服务器…');
   try{
     await api('/api/license/save',{server:licenseServer});
     const d=await api('/api/license/check',{server:licenseServer,profile});
     setLicenseCheck(d);setMsg(d.message);
   }catch(e){setMsg(e.message)}finally{setBusy(false)}
 }
 return h('section',{className:'cw'},h('h3',null,'双试块准静态压缩'),h('p',null,'两个 10 mm 立方体 · 下端固定，上端位移加载 · 单位 mm、N、s、t'),
   !local?h('p',null,'要写回本机文件和提交求解，请双击项目目录中的「启动仿真工作台.cmd」。'):null,
   draft&&h('fieldset',{disabled:busy},h('legend',null,'材料与面面接触'),
     ...draft.materials.map((m,i)=>h('div',{className:'cwrow',key:i},h('strong',null,(i?'上试块':'下试块')+' · MID '+(i+1)),
       num('密度（t/mm³）',m.density,v=>material(i,'density',v)),num('弹性模量（MPa）',m.young,v=>material(i,'young',v)),num('泊松比',m.poisson,v=>material(i,'poisson',v)))),
     h('div',{className:'cwrow'},h('label',null,'接触两侧',h('select',{value:draft.contact.slave,onChange:e=>{const s=Number(e.target.value);contact({slave:s,master:3-s})}},
       h('option',{value:2},'从面：上试块 / 主面：下试块'),h('option',{value:1},'从面：下试块 / 主面：上试块'))),
       num('静摩擦系数',draft.contact.static,v=>contact({static:v})),num('动摩擦系数',draft.contact.dynamic,v=>contact({dynamic:v})))),
   saved&&h('div',null,
     h('p',null,h('label',null,'LS-DYNA 启动方式　',h('select',{disabled:busy,value:profile,onChange:e=>setProfile(e.target.value)},
       h('option',{value:'msmpi'},'LS-Run MS-MPI 单精度（1 个 MPI 进程）'),
       h('option',{value:'smp'},'SMP 双精度（1 核）')))),
     h('p',null,h('label',null,'LS-DYNA 许可服务器　',h('input',{disabled:busy,value:licenseServer,onChange:e=>setLicenseServer(e.target.value),placeholder:'端口@主机名',size:37}))),
     h('button',{disabled:busy,onClick:checkLicense},'保存并检查 dyna 许可'),
     licenseCheck&&h('div',null,h('p',null,licenseCheck.message),
       h('p',null,licenseCheck.endpoints.join('；')),
       h('p',null,'求解器：'+licenseCheck.solver),
       h('pre',null,licenseCheck.output))),
   saved&&h('div',null,h('button',{disabled:busy||!dirty,onClick:()=>action(false)},'保存并回读 K 文件'),' ',
     h('button',{disabled:busy||info?.phase==='运行中',onClick:()=>action('lsdyna')},'保存并提交 LS-DYNA'),' ',
     h('a',{href:'/compression.k',download:'compression.k'},'下载已保存的 K 文件'),
     h('p',null,dirty?'有未保存的修改':'磁盘版本 '+saved.revision.slice(0,12)),h('p',null,saved.path),
     h('details',null,h('summary',null,'查看已保存的关键字（原始 K 文件）'),h('pre',null,saved.source))),
   h('p',{role:'status'},msg),
   job&&h('div',null,h('h4',null,'任务 '+job+' · '+(info?.phase||'正在读取')+(info?' · '+(info.engine==='local_hex8'?'本地 HEX8':'LS-DYNA'):'')),
     info&&h('div',null,h('p',null,info.path),
       info.launch&&h('p',null,'求解器：'+info.launch.solver+'　启动方式：'+info.launch.profile),
       info.result&&h('div',null,h('p',null,'压缩量 '+info.result.displacement_mm+' mm　载荷 '+info.result.load_n.toFixed(2)+' N　支座反力 '+info.result.support_n.toFixed(2)+' N'),
         h('p',null,'平均接触压强 '+info.result.pressure_mpa.toFixed(3)+' MPa　界面状态：'+info.result.regime),
         h('svg',{viewBox:'0 0 420 150',width:'100%',height:150,role:'img','aria-label':'本地准静态计算载荷–位移曲线'},
           h('path',{d:'M60 12 V119 H395',fill:'none',stroke:'#9eacba'}),
           h('polyline',{fill:'none',stroke:'#6ee7cf',strokeWidth:3,points:info.result.history.map(row=>(60+330*row[1]/info.result.displacement_mm)+','+(119-99*row[2]/info.result.load_n)).join(' ')}),
           h('text',{x:2,y:20,fill:'white',fontSize:11},info.result.load_n.toFixed(0)+' N'),
           h('text',{x:55,y:137,fill:'white',fontSize:11},'0'),h('text',{x:342,y:137,fill:'white',fontSize:11},'0.01 mm')),
         h('p',null,'每块一个八节点实体单元，小变形线弹性，单调轴向加载；未计入惯性。'),
         ['compression.k','force-displacement.csv','result.json'].map(f=>h('p',{key:f},h('a',{href:'/results/'+job+'/'+f,download:f},f)))),
       info.license?.endpoints?.length>0&&h('p',null,'提交时的许可服务器检查：'+info.license.endpoints.join('；')),
       info.detail?h('p',null,info.detail):info.phase==='许可错误'&&h('p',null,'本次未取得求解许可。请核对本次提交使用的许可服务器。'),
       h('p',null,'已有文件：'+info.files.join('、')),h('pre',null,info.log))));
};
