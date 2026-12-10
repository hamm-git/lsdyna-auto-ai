/* Browser-side static beam calculation for the standalone project panel. */
(() => {
  const form = document.getElementById('command-form');
  const input = form.elements.command;
  const feedback = document.getElementById('command-feedback');
  const key = 'beam-command:' + window.activeCase;
  const number = '([+-]?(?:\\d+(?:\\.\\d*)?|\\.\\d+))';
  const fields = [
    ['length_mm','(?:梁长(?:度)?|长度|长)', 'mm|cm|m|毫米|厘米|米'],
    ['width_mm','(?:梁宽(?:度)?|宽度|宽)', 'mm|cm|m|毫米|厘米|米'],
    ['height_mm','(?:梁高(?:度)?|截面高(?:度)?|高度|厚度|高|厚)', 'mm|cm|m|毫米|厘米|米'],
    ['young_mpa','(?:弹性模量|杨氏模量|E)', 'GPa|MPa|吉帕|兆帕'],
    ['downward_load_n','(?:向下(?:施加)?(?:集中)?(?:力|载荷)?|端部载荷|载荷|加载力)', 'kN|N|千牛|牛']
  ];
  const scale = {cm:10,'厘米':10,m:1000,'米':1000,gpa:1000,'吉帕':1000,kn:1000,'千牛':1000};
  function parameters(text) {
    if (/冲击|扭转|屈曲|塑性|瞬态|简支|分布载荷|向上|两端固定|两端固支|ls.?dyna|abaqus|ansys/i.test(text))
      throw Error('当前页支持左端固支、右端向下集中力的线弹性静力梁。该指令超出范围。');
    const p = {...(window.ARCHIVE.kind==='beam'?window.ARCHIVE.params:{})};
    let remaining = text, count=0;
    for (const [field,label,units] of fields) {
      const re = new RegExp(label+'\\s*(?:(?:从|由)\\s*'+number+'\\s*(?:'+units+')?\\s*)?(?:修改为|设置为|设为|改成|改为|取为|取|为|=|：|:)?\\s*'+number+'\\s*('+units+')?(?![A-Za-z])','gi');
      remaining=remaining.replace(re,(_,old,val,unit)=>{
        const v=Number(val)*(scale[(unit||'').toLowerCase()]||1);
        if(!Number.isFinite(v)||v<=0)throw Error('参数必须为正数');
        p[field]=v;count++;return '';
      });
    }
    if (!count || /\d/.test(remaining)) throw Error('有参数未能识别。请按“长 200 mm，宽 20 mm，高 10 mm，弹性模量 210 GPa，向下载荷 100 N”输入。');
    const extra=remaining.replace(/矩形截面|矩形|悬臂梁|截面|集中力|左端固支|左端固定|右端|自由端|集中|其余不变|其余保持不变|保持不变|重新计算|重新建模|重新|计算|建模|生成|创建|建立|一根|一条|请|帮我|把|将|向下|并|的|[\s，,。；;、：:]/g,'');
    if(extra)throw Error('还有未识别的要求：“'+extra+'”。当前支持设置矩形悬臂梁的长、宽、高、弹性模量和向下端载荷。');
    for (const [field,label] of fields) if(!p[field])throw Error('当前没有可沿用的梁参数，请填写完整示例中的五项。');
    return p;
  }
  function solve(p) {
    const {length_mm:L,width_mm:b,height_mm:h,young_mpa:E,downward_load_n:F}=p;
    const I=b*h**3/12, ref=-F*L**3/(3*E*I);
    if(L/h<10 || Math.abs(ref)>L*.05)throw Error('当前模型要求长高比至少 10，预计挠度不超过梁长的 5%。');
    const n=20,dx=L/n,nd=2*(n+1);
    const K=Array.from({length:nd},()=>new Float64Array(nd));
    const ke=[[12,6*dx,-12,6*dx],[6*dx,4*dx**2,-6*dx,2*dx**2],[-12,-6*dx,12,-6*dx],[6*dx,2*dx**2,-6*dx,4*dx**2]];
    for(let e=0;e<n;e++)for(let i=0;i<4;i++)for(let j=0;j<4;j++) K[2*e+i][2*e+j]+=E*I/dx**3*ke[i][j];
    const rhs=new Float64Array(nd);rhs[nd-2]=-F;
    // Eliminate the free degrees of freedom; fixed-end rows retain their reactions.
    for(let k=2;k<nd;k++)for(let i=k+1;i<nd;i++){
      const m=K[i][k]/K[k][k];if(!m)continue;
      for(let j=k;j<nd;j++)K[i][j]-=m*K[k][j];
      rhs[i]-=m*rhs[k];
    }
    const u=new Float64Array(nd);
    for(let i=nd-1;i>=2;i--){let v=rhs[i];for(let j=i+1;j<nd;j++)v-=K[i][j]*u[j];u[i]=v/K[i][i];}
    const react=i=>K[i].reduce((sum,k,j)=>sum+k*u[j],0);
    const tip=u[nd-2],force=react(0),moment=react(1);
    if(![tip,force,moment].every(Number.isFinite)||Math.abs(tip/ref-1)>1e-6||Math.abs(force/F-1)>1e-6||Math.abs(moment/(F*L)-1)>1e-6)throw Error('数值复核失败。');
    const nodes=[],deformed=[],shells=[[1,0,1,2,3]],rows=['x_mm,vertical_displacement_mm,rotation_rad'];
    for(let i=0;i<=n;i++){
      for(const [y,z] of [[-b/2,-h/2],[b/2,-h/2],[b/2,h/2],[-b/2,h/2]]){
        nodes.push([i*dx,y,z]);deformed.push([i*dx-z*u[2*i+1],y,z+u[2*i]]);
      }
      rows.push([i*dx,u[2*i],u[2*i+1]].join(','));
      if(i)for(let j=0;j<4;j++){const k=(j+1)%4;shells.push([1,4*(i-1)+j,4*(i-1)+k,4*i+k,4*i+j]);}
    }
    shells.push([1,80,81,82,83]);
    const name='beam-'+Date.now();
    return {kind:'beam',name,total:n+1,params:p,deformed,files:['model.json','displacement.csv','result.json'],csv:rows.join('\n'),status:'计算完成，解析解和支座平衡复核通过',
      metrics:{tip_mm:tip,root_mpa:Math.abs(moment)*h/(2*I),reaction_n:force,reference_mm:ref},
      mesh:{ok:true,nodes,shells,meta:{parts:{1:'矩形悬臂梁'},nodes:nodes.length,shells:shells.length,source:'model.json',generated_from:'model.json',run_dir:name}}};
  }
  try {
    const old=JSON.parse(sessionStorage.getItem(key));
    if(old){window.ARCHIVE=old; document.getElementById('case-title').textContent='静力仿真 / '+old.name;input.value=old.command;feedback.textContent='上次指令已完成 · 自由端位移 '+old.metrics.tip_mm.toFixed(5)+' mm';}
  } catch {}
  form.addEventListener('submit',e=>{
    e.preventDefault();
    try {
      const text=input.value.trim(), data=solve(parameters(text));data.command=text;
      sessionStorage.setItem(key,JSON.stringify(data));sessionStorage.setItem('case-tab','report');location.reload();
    } catch(err){feedback.textContent=err.message;}
  });
  input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing&&(e.ctrlKey||e.metaKey)){e.preventDefault();form.requestSubmit();}});
  window.beamFile = file => {
    const a=window.ARCHIVE;
    if(!a.csv)return 'runs/'+a.name+'/'+file;
    const text=file==='displacement.csv'?a.csv:JSON.stringify(file==='result.json'?a.metrics:{parameters:a.params,elements:20,fixed_node:0,load_node:20},null,2);
    return 'data:'+(file.endsWith('.csv')?'text/csv':'application/json')+';charset=utf-8,'+encodeURIComponent(text);
  };
})();
