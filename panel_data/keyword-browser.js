/* Read-only keyword browser. Source lines are sliced lazily for large meshes. */
window.KeywordBrowser = function KeywordBrowser({active}) {
  const h=React.createElement;
  const [doc,setDoc]=React.useState(null);
  const [message,setMessage]=React.useState('');
  const [query,setQuery]=React.useState('');
  const [group,setGroup]=React.useState('');
  const [selected,setSelected]=React.useState(0);
  const [page,setPage]=React.useState(0);
  const [opened,setOpened]=React.useState(false);
  const version=React.useRef(0);
  const perPage=80;
  const groups={MAT:'材料',PART:'部件',SECTION:'截面',CONTACT:'接触',NODE:'节点',ELEMENT:'单元',SET:'集合',BOUNDARY:'边界',CONTROL:'控制',DATABASE:'输出'};
  function read(bytes,name,source,seq){
    if(seq!==version.current)return;
    let text;
    try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes)}
    catch{text=new TextDecoder('gb18030').decode(bytes)}
    const lines=text.split(/\r\n|\n|\r/);
    if(lines.at(-1)==='')lines.pop();
    const blocks=[];
    lines.forEach((line,i)=>{
      const match=/^\s*(\*[^\s,$]+)/.exec(line);
      if(!match)return;
      if(blocks.length)blocks[blocks.length-1].end=i;
      const key=match[1].toUpperCase();
      blocks.push({key,start:i,end:lines.length,group:groups[key.slice(1).split('_')[0]]||'其他'});
    });
    if(!blocks.length)throw Error('未找到以 * 开头的关键字。');
    setDoc({name,source,lines,blocks});setQuery('');setGroup('');setSelected(0);setPage(0);setMessage('');
  }
  React.useEffect(()=>{
    if(!active||opened||doc||ARCHIVE.kind==='beam')return;
    setOpened(true);
    const seq=++version.current;
    const tag=document.createElement('script');
    setMessage('正在读取算例原始 K 文件…');
    tag.src='panel_data/keywords/'+encodeURIComponent(ARCHIVE.name)+'.js';
    tag.onload=async()=>{
      try{
        const payload=window.deckPayload;
        if(payload.folder!==ARCHIVE.name)throw Error('当前算例与文件不一致');
        const bytes=Uint8Array.from(atob(payload.packed),c=>c.charCodeAt(0));
        const raw=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
        read(raw,payload.name,payload.folder,seq);
      }catch(e){if(seq===version.current)setMessage('读取失败，请从下方选择原始 K 文件。'+e.message)}
      finally{tag.remove();delete window.deckPayload;}
    };
    tag.onerror=()=>{if(seq===version.current)setMessage('未找到归档副本，请选择原始 K 文件。');tag.remove()};
    document.head.appendChild(tag);
  },[active,opened,doc]);
  async function upload(e){
    const file=e.target.files[0];if(!file)return;
    const seq=++version.current;
    setMessage('正在读取 '+file.name);
    try{read(await file.arrayBuffer(),file.name,'手动打开',seq)}
    catch(err){if(seq===version.current)setMessage(err.message)}
    e.target.value='';
  }
  const indices=doc?doc.blocks.map((b,i)=>i).filter(i=>{
    const b=doc.blocks[i];return (!group||group===b.group)&&b.key.includes(query.trim().toUpperCase())
  }):[];
  const index=indices.includes(selected)?selected:indices[0];
  const block=doc&&doc.blocks[index];
  const pages=block?Math.ceil((block.end-block.start)/perPage):0;
  const current=Math.max(0,Math.min(page,pages-1));
  const start=block?block.start+current*perPage:0;
  return h('section',{hidden:!active,className:'keyword-browser'},
    h('h3',null,'K 文件关键字'),
    h('label',null,'打开本地 K 文件　',h('input',{type:'file',accept:'.k,.key,.dyn,.inc,.txt',onChange:upload})),
    message&&h('p',{role:'status'},message),
    !doc&&ARCHIVE.kind==='beam'&&h('p',null,'当前悬臂梁使用内置梁求解器，没有生成 K 文件。可以在上方打开已有文件。'),
    doc&&h('div',null,h('p',null,doc.source+' / '+doc.name+'　·　'+doc.blocks.length+' 个关键字块'),
      h('label',null,'分组　',h('select',{value:group,onChange:e=>{setGroup(e.target.value);setPage(0)}},h('option',{value:''},'全部'),[...new Set(doc.blocks.map(b=>b.group))].map(g=>h('option',{key:g},g)))),
      h('label',null,'　查找　',h('input',{value:query,placeholder:'如 PART、MAT、CONTACT',onChange:e=>{setQuery(e.target.value);setPage(0)}})),
      h('div',{className:'keyword-columns'},h('select',{'aria-label':'关键字块',size:12,value:index===undefined?'':String(index),onChange:e=>{setSelected(Number(e.target.value));setPage(0)}},indices.map(i=>h('option',{value:String(i),key:i},doc.blocks[i].key+'　L'+(doc.blocks[i].start+1)))),
      block?h('div',null,h('strong',null,block.key),h('span',null,'　原文件第 '+(start+1)+'–'+Math.min(start+perPage,block.end)+' 行'),
      h('pre',null,doc.lines.slice(start,Math.min(start+perPage,block.end)).join('\n')),
      pages>1&&h('div',null,h('button',{disabled:current===0,onClick:()=>setPage(current-1)},'上一页'),' '+(current+1)+' / '+pages+' ',h('button',{disabled:current+1===pages,onClick:()=>setPage(current+1)},'下一页'))):h('p',null,'没有匹配的关键字。'))));
};
