'use strict';
// Keep only sanitized, timestamped local observations in this page's memory.
const GitDesk=(()=>{
 const cache=new Map(),reading=new Map();
 const key=p=>JSON.stringify([db.workspace_tag,p.id,p.root]);
 const args=p=>({p:p.id,...(route==='git'&&q.id?{id:q.id}:{})});
 const info=v=>({same:'与本地上游记录相同',ahead:'本地领先 '+v.ahead+' 个提交',
   behind:'本地落后 '+v.behind+' 个提交',diverged:'已分叉，领先 '+v.ahead+'，落后 '+v.behind,
   untracked:'未设置上游',unavailable:'缺少上游本地记录',unborn:'暂无本地提交',unknown:'差距待核对'})[v.state];
 const compact=d=>d.state==='repository'?(d.branch||'分离状态')+' · '+(d.head?.slice(0,7)||'暂无提交'):
    d.state==='directory'?'未关联仓库':'需核对';
 function anchor(p,mode){
  if(!p)return '';
  const c=cache.get(key(p));
  const contents=mode==='home'?link('git','Git'+(c?' · '+compact(c):''),args(p),'strong'):'正在识别本地仓库…';
  const tag=mode==='home'?'span':'div';
  return '<'+tag+' class="git-place git-'+mode+'" data-project="'+esc(p.id)+'" data-mode="'+mode+'">'+contents+'</'+tag+'>';
 }
 function page(){
  const p=project(q.p);
  if(!p)return title('Git','请先选择已登记的项目。',link('projects','项目中心',{},'button'));
  const e=q.id&&ReceiptDesk.find(q.id,p.id);
  if(q.id&&e&&e.kind!=='goal.delivered')return title('Git · '+p.name,'这份凭据仅支持只读查看。提交或推送须另行核对可用版本和范围。',ReceiptDesk.href(e));
  if(q.id&&!e)return title('Git · '+p.name,'交付编号与项目不匹配，请返回原项目。',link('project','项目中心',{p:p.id},'button'));
  if(q.view==='changes')return ChangeDesk.page(p,e);
  if(q.view==='push'&&p.id===db.execution)return PublishDesk.page(p,e);
  return title('Git · '+p.name,p.root,(e?ReceiptDesk.href(e):'')+link('project','项目中心',{p:p.id},'button','folder')+
   b('git.refresh','重新读取本地','restart','',{p:p.id})+
   (p.id===db.execution?link('git','审查变更',ChangeDesk.scope(p.id,e?.id),'button primary','list')+PublishDesk.linkTo(p.id,null,e?.id):''))+anchor(p,'page')+PushHistory.panel(p.id)+ChangeDesk.history(p.id);
 }
 function remote(r){
  const short=r.ref?'本地记录 · '+r.ref:'未选目标分支';
  return '<div class="repo-remote"><div><strong>'+esc(r.name||'名称已隐藏')+'</strong>'+
   (r.tracking?pill('accepted','当前上游'):'')+small('此引用未核验')+'</div>'+
   '<div>'+small('推送地址')+'<b>'+esc(r.push||'无法安全展示')+'</b>'+
   (r.fetch!==r.push?small('拉取 · '+(r.fetch||'地址已隐藏')):'')+
   (r.destinations>1?small('配置了多个推送地址，请先逐一核对。'):'')+'</div><div>'+small(short)+
   (r.recorded?'<code>'+esc(r.recorded)+'</code>':'暂无本地记录')+'</div></div>';
 }
 function paint(p,d,mode,lost=false){
  const stale=offline||lost;
  const note=(stale?'断开 · 上次本地记录 ':'本地读取 ')+date(d.captured);
  if(mode==='home')return link('git','Git · '+(stale?'上次记录 · ':'')+compact(d),args(p),'strong');
  if(mode==='card')return '<span><b>Git · '+esc(compact(d))+'</b>　'+esc(d.state==='repository'?
    (d.upstream||'未设置上游')+' · '+d.remotes.length+' 个远端，未在线核验':d.message)+small(note)+'</span>'+
     link('git','查看仓库',args(p),'button','right');
  const help='<details class="repo-help" data-log="repo-help-'+esc(p.id)+'"><summary>初始化、克隆与添加远端</summary>'+
    '<p>初始化会在当前目录新建 .git，克隆会从远端下载到新目录，添加远端会修改本地仓库配置。三项都需要单独选择范围并确认。此处仅读取当前目录，不执行这些操作。</p></details>';
  if(d.state!=='repository')return box(d.state==='directory'?'当前目录没有独立仓库':'未能核对 Git',
    '<p>'+esc(d.message)+'</p>'+small(note)+help);
  return '<div class="repo-head">'+box('本地工作树',small(note)+
    '<div class="repo-grid"><div>'+small('当前分支')+'<b>'+esc(d.branch||'分离状态')+'</b></div>'+
    '<div>'+small('上游 · 本地记录')+'<b>'+esc(d.upstream||'无')+'</b></div>'+
    '<div>'+small('相对本地记录')+'<b>'+esc(info(d.tracking))+'</b></div></div>'+
    '<div class="repo-head-id">'+small('本地提交')+'<code>'+esc(d.head||'暂无提交')+'</code></div>')+
    box('远端仓库 · '+d.remotes.length,'<p>下方是项目内的 Git 配置和本地引用。当前概况未核验远端引用。按提交核对时请查看推送记录。</p>'+
     (d.remotes.map(remote).join('')||empty('未配置远端。'))+help)+'</div>';
 }
 async function sync(force=false){
  const node=$('.git-place');
  if(node?.closest('.first-options:not([open])'))return;
  if(!node)return;
  const {project:id,mode}=node.dataset,p=project(id);
  if(!p)return;
  const k=key(p),cached=cache.get(k);
  if(mode==='home'&&id!==db.execution&&!cached)return;
  const draw=(d,lost=false)=>{
   if(!node.isConnected)return;
   const logs=[...node.querySelectorAll('details[open]')].map(v=>v.dataset.log);
   node.innerHTML=paint(p,d,mode,lost);
   node.dataset.state=d.state;
   for(const details of node.querySelectorAll('details[data-log]'))details.open=logs.includes(details.dataset.log);
  };
  if(offline||!force&&cached&&mode!=='page'&&Date.now()-Date.parse(cached.captured)<60000){
   if(cached)draw(cached);
   else node.textContent='离线，暂无本地记录。';
   return;
  }
  try{
   if(!reading.has(k)){
    const req=fetch('/api/git?project='+encodeURIComponent(p.id),{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(15000)})
     .then(res=>{if(!res.ok)throw Error();return res.json()}).finally(()=>reading.delete(k));
    reading.set(k,req);
   }
   const data=await reading.get(k);
   if(data.project!==id||!data.state)throw Error();
   cache.set(k,data);draw(data);
  }catch{
   if(cached)draw(cached,true);
   else if(node.isConnected)node.textContent='暂时无法读取 Git，请刷新后再试。';
  }
 }
 return {anchor,page,sync};
})();
