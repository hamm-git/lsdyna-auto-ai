'use strict';
/* Local WebGL surface renderer. Values and positions come from the archived K/d3plot. */
window.Workbench3D=class {
  constructor(){
    this.canvas=document.getElementById('three-canvas');this.status=document.getElementById('three-status');
    this.mode=document.getElementById('three-mode');this.frame=document.getElementById('three-frame');
    this.play=document.getElementById('three-play');this.time=document.getElementById('three-time');
    this.legend=document.getElementById('three-legend');this.lo=document.getElementById('three-min');this.hi=document.getElementById('three-max');
    this.theta=-.6;this.phi=.35;this.zoom=1.2;this.key='';this.sequence=0;this.playing=false;this.data=null;
    this.gl=this.canvas.getContext('webgl',{antialias:true,alpha:false});
    if(!this.gl)throw Error('浏览器未提供 WebGL，不能显示三维模型。');
    this.setup();
    this.mode.onchange=()=>this.load(this.task,this.caseId);
    this.frame.oninput=()=>{this.playing=false;this.play.textContent='播放动画';this.draw();};
    this.play.onclick=()=>{this.playing=!this.playing;this.play.textContent=this.playing?'暂停动画':'播放动画';if(this.playing)this.animate();};
    document.getElementById('three-reset').onclick=()=>{this.theta=-.6;this.phi=.35;this.zoom=1.2;this.draw();};
    let drag=null;
    this.canvas.onpointerdown=e=>{drag=[e.clientX,e.clientY];this.canvas.setPointerCapture(e.pointerId);};
    this.canvas.onpointermove=e=>{if(!drag)return;this.theta+=(e.clientX-drag[0])*.009;this.phi=Math.max(-1.5,Math.min(1.5,this.phi+(e.clientY-drag[1])*.009));drag=[e.clientX,e.clientY];this.draw();};
    this.canvas.onpointerup=()=>drag=null;this.canvas.onpointercancel=()=>drag=null;
    this.canvas.addEventListener('wheel',e=>{e.preventDefault();this.zoom=Math.max(.25,Math.min(8,this.zoom*(e.deltaY>0?.9:1.1)));this.draw();},{passive:false});
    new ResizeObserver(()=>this.draw()).observe(this.canvas);
  }
  setup(){
    const g=this.gl;
    const vs='attribute vec3 pos; attribute float scalar; attribute float part; uniform vec3 center; uniform float size; uniform float theta; uniform float phi; uniform float zoom; uniform float aspect; varying float v; varying float p; varying vec3 xyz; void main(){ vec3 q=(pos-center)/size; float c=cos(theta),s=sin(theta); q=vec3(c*q.x-s*q.y,s*q.x+c*q.y,q.z); c=cos(phi);s=sin(phi); q=vec3(q.x,c*q.y-s*q.z,s*q.y+c*q.z); xyz=q; gl_Position=vec4(q.x*zoom/aspect,q.y*zoom,q.z*.35,1.0); v=scalar;p=part; }';
    const ext=g.getExtension('OES_standard_derivatives');
    const shading=ext?'vec3 normal=normalize(cross(dFdx(xyz),dFdy(xyz)));float light=.55+.45*abs(dot(normal,normalize(vec3(.4,.6,1.))));':'float light=.85;';
    const fs=(ext?'#extension GL_OES_standard_derivatives : enable\n':'')+'precision mediump float; varying float v; varying float p; varying vec3 xyz; uniform float field; uniform float vmin; uniform float vmax; void main(){ vec3 col; if(field<.5){float h=mod(abs(p)*.173,1.);col=.48+.34*cos(6.28318*(h+vec3(0.,.333,.667)));}else{float t=clamp((v-vmin)/max(vmax-vmin,1.e-30),0.,1.);col=clamp(vec3(1.5-abs(4.*t-3.),1.5-abs(4.*t-2.),1.5-abs(4.*t-1.)),0.,1.);} '+shading+' gl_FragColor=vec4(col*light,1.); }';
    const compile=(type,src)=>{let s=g.createShader(type);g.shaderSource(s,src);g.compileShader(s);if(!g.getShaderParameter(s,g.COMPILE_STATUS))throw Error('三维着色器初始化失败：'+g.getShaderInfoLog(s));return s;};
    this.program=g.createProgram();g.attachShader(this.program,compile(g.VERTEX_SHADER,vs));g.attachShader(this.program,compile(g.FRAGMENT_SHADER,fs));g.linkProgram(this.program);
    if(!g.getProgramParameter(this.program,g.LINK_STATUS))throw Error('三维显示初始化失败。');g.useProgram(this.program);g.enable(g.DEPTH_TEST);
    this.buffers={};for(const name of ['pos','scalar','part']){this.buffers[name]=g.createBuffer();const loc=g.getAttribLocation(this.program,name);g.bindBuffer(g.ARRAY_BUFFER,this.buffers[name]);g.enableVertexAttribArray(loc);g.vertexAttribPointer(loc,name==='pos'?3:1,g.FLOAT,false,0,0);}
    this.uniform={};for(const name of ['center','size','theta','phi','zoom','aspect','field','vmin','vmax'])this.uniform[name]=g.getUniformLocation(this.program,name);
  }
  async open(task,caseId,viewerUnits){this.task=task;this.caseId=caseId;this.viewerUnits=viewerUnits;return this.load(task,caseId);}
  async load(task,caseId){
    if(!task||!caseId){this.status.textContent='请先选择一个模型任务。';return;}
    this.task=task;this.caseId=caseId;this.playing=false;this.play.textContent='播放动画';
    const mode=this.mode.value||'model',kind=mode==='model'?'model':'result',key=task.id+'/'+caseId+'/'+kind;
    if(this.key!==key){
      const seq=++this.sequence;this.data=null;this.key='';this.play.disabled=true;this.frame.disabled=true;this.legend.hidden=true;
      this.status.textContent=kind==='model'?'正在生成三维模型，请稍候…':'正在读取实际 d3plot 结果，请稍候…';
      try{
        const r=await fetch('/api/batches/'+task.id+'/'+caseId+'/'+kind+'-3d.bin',{cache:'no-store'});
        if(!r.ok){let d=await r.json();throw Error(d.error||'三维数据读取失败。');}
        const buf=await r.arrayBuffer();if(seq!==this.sequence)return;
        this.data=this.parse(buf);this.key=key;this.prepare();
      }catch(e){if(seq===this.sequence){this.status.textContent=e.message;this.clear();}return;}
    }
    if(mode==='stress'&&!this.data.meta.stress){this.status.textContent='结果中没有可用的实体应力数据，请使用 LS-PrePost 查看。';this.clear();return;}
    this.frame.max=String(this.data.meta.frames-1);this.frame.value='0';
    this.frame.disabled=kind==='model'||this.data.meta.frames<2;this.play.disabled=this.frame.disabled;
    this.status.textContent=(kind==='model'?'模型来自当前 K 文件；无网格线。':mode==='stress'?'等效应力：每个实体的积分点应力平均后计算 von Mises，按单元着色。':'位移大小：当前节点位置相对 K 模型初始坐标的位移。')+(kind==='result'&&this.viewerUnits?' 此任务原单位记录为毫米制；此处按您确认的 SI 标注，其他结果需复核单位。':'');
    if(kind==='result'&&this.data.meta.totalFrames>this.data.meta.frames)this.status.textContent+=' 为保证流畅，显示 '+this.data.meta.frames+' / '+this.data.meta.totalFrames+' 个输出帧。';
    this.draw();
  }
  parse(buf){
    const bytes=new Uint8Array(buf);if(new TextDecoder().decode(bytes.slice(0,8))!=='WB3D0001')throw Error('三维数据格式无效。');
    const n=new DataView(buf).getUint32(8,true);const meta=JSON.parse(new TextDecoder().decode(bytes.slice(12,12+n)));let off=12+n;
    const read=(T,count)=>{const length=count*T.BYTES_PER_ELEMENT;if(off+length>buf.byteLength)throw Error('三维数据不完整。');let a=new T(buf.slice(off,off+length));off+=length;return a;};
    const base=read(Float32Array,meta.nodes*3),tri=read(Uint32Array,meta.triangles*3),part=read(Int32Array,meta.triangles),positions=read(Float32Array,meta.frames*meta.nodes*3);
    const stress=meta.stress?read(Float32Array,meta.frames*meta.triangles):null;
    if(off!==buf.byteLength)throw Error('三维数据长度不匹配。');return {meta,base,tri,part,positions,stress};
  }
  prepare(){
    const d=this.data,n=d.meta.triangles;this.expanded=new Float32Array(n*9);this.values=new Float32Array(n*3);this.partExpanded=new Float32Array(n*3);
    for(let i=0;i<n;i++)this.partExpanded.fill(d.part[i],i*3,i*3+3);
    const low=[Infinity,Infinity,Infinity],high=[-Infinity,-Infinity,-Infinity];
    for(let i=0;i<d.base.length;i+=3)for(let j=0;j<3;j++){low[j]=Math.min(low[j],d.base[i+j]);high[j]=Math.max(high[j],d.base[i+j]);}
    this.center=low.map((x,i)=>(x+high[i])/2);this.size=Math.max(...low.map((x,i)=>high[i]-x),1e-20);
    this.ranges={};
    if(d.stress){let a=Infinity,b=-Infinity;for(const x of d.stress)if(Number.isFinite(x)){a=Math.min(a,x);b=Math.max(b,x);}this.ranges.stress=[a,b];}
    if(d.meta.source==='d3plot'){let a=Infinity,b=-Infinity;const count=d.meta.nodes*3;for(let f=0;f<d.meta.frames;f++)for(let j=0;j<count;j+=3){const k=f*count+j,x=Math.hypot(d.positions[k]-d.base[j],d.positions[k+1]-d.base[j+1],d.positions[k+2]-d.base[j+2]);if(Number.isFinite(x)){a=Math.min(a,x);b=Math.max(b,x);}}this.ranges.displacement=[a,b];}
    const g=this.gl;g.bindBuffer(g.ARRAY_BUFFER,this.buffers.part);g.bufferData(g.ARRAY_BUFFER,this.partExpanded,g.STATIC_DRAW);
  }
  clear(){const g=this.gl;g.clearColor(.965,.98,.98,1);g.clear(g.COLOR_BUFFER_BIT|g.DEPTH_BUFFER_BIT);}
  draw(){
    if(!this.data)return;const g=this.gl,rect=this.canvas.getBoundingClientRect();if(!rect.width||!rect.height)return;
    const ratio=Math.min(window.devicePixelRatio||1,2);this.canvas.width=Math.round(rect.width*ratio);this.canvas.height=Math.round(rect.height*ratio);g.viewport(0,0,this.canvas.width,this.canvas.height);this.clear();
    const d=this.data,frame=Number(this.frame.value)||0,mode=this.mode.value||'model',offset=frame*d.meta.nodes*3;
    for(let i=0;i<d.tri.length;i++){
      const node=d.tri[i],j=node*3,k=offset+j,o=i*3;this.expanded[o]=d.positions[k];this.expanded[o+1]=d.positions[k+1];this.expanded[o+2]=d.positions[k+2];
      this.values[i]=mode==='stress'?d.stress[frame*d.meta.triangles+Math.floor(i/3)]:mode==='displacement'?Math.hypot(d.positions[k]-d.base[j],d.positions[k+1]-d.base[j+1],d.positions[k+2]-d.base[j+2]):0;
    }
    g.useProgram(this.program);for(const [name,data] of [['pos',this.expanded],['scalar',this.values]]){g.bindBuffer(g.ARRAY_BUFFER,this.buffers[name]);g.bufferData(g.ARRAY_BUFFER,data,g.DYNAMIC_DRAW);}
    g.uniform3fv(this.uniform.center,this.center);g.uniform1f(this.uniform.size,this.size);g.uniform1f(this.uniform.theta,this.theta);g.uniform1f(this.uniform.phi,this.phi);g.uniform1f(this.uniform.zoom,this.zoom);g.uniform1f(this.uniform.aspect,rect.width/rect.height);
    const range=this.ranges[mode]||[0,1];g.uniform1f(this.uniform.field,mode==='model'?0:1);g.uniform1f(this.uniform.vmin,range[0]);g.uniform1f(this.uniform.vmax,range[1]);g.drawArrays(g.TRIANGLES,0,d.tri.length);
    this.legend.hidden=mode==='model';const unit=mode==='stress'?d.meta.stressUnit:(d.meta.lengthUnit||this.task.units?.length||'原模型长度单位');
    this.lo.textContent=Number(range[0]).toPrecision(3)+' '+unit;this.hi.textContent=Number(range[1]).toPrecision(3)+' '+unit;
    this.time.textContent=d.meta.times.length?'时间 '+Number(d.meta.times[frame]).toExponential(3)+' s（'+(frame+1)+' / '+d.meta.frames+'）':'帧 '+(frame+1)+' / '+d.meta.frames;
  }
  animate(){if(!this.playing)return;const now=performance.now();if(!this.last||now-this.last>150){this.frame.value=String((Number(this.frame.value)+1)%this.data.meta.frames);this.draw();this.last=now;}requestAnimationFrame(()=>this.animate());}
  stop(){this.playing=false;this.play.textContent='播放动画';++this.sequence;}
};
