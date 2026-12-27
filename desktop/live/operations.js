'use strict';

// Local observations only. IDs from different linked ledgers never share a task key.
const ControlRoom = (() => {
  const names = {monitor:'运行总览', meter:'上下文', agents:'Agent 协作', timeline:'交接时间线',
    watch:'无人值守', tokens:'Token 用量', alerts:'异常中心'};
  const has = key => Object.hasOwn(names,key);
  const paths = {
    monitor:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    meter:'M3 18a10 10 0 1 1 18 0H3z M12 14l5-6 M7 10l-1-1 M12 7V5 M18 14h2',
    agents:'M9 3h6v5H9z M3 16h6v5H3z M15 16h6v5h-6z M12 8v4 M6 16v-4h12v4',
    timeline:'M4 5v6h6 M4 11a8.7 8.7 0 1 1 2 7 M12 7v5l4 2',
    watch:'M20 14.5A9 9 0 0 1 9.5 4 9 9 0 1 0 20 14.5z M18 3v6 M15 6h6',
    tokens:'M4 20V10h3v10z M11 20V4h3v16z M18 20v-7h3v7z',
    alerts:'M18 9a6 6 0 1 0-12 0c0 6-3 6-3 8h18c0-2-3-2-3-8 M10 20a2.5 2.5 0 0 0 4 0',
    next:'M9 5l7 7-7 7', issue:'M12 3L2 20h20L12 3z M12 9v5 M12 17v.1',
    projects:'M3 5h7l2 2h9v12H3z', pulse:'M2 12h5l3-8 4 16 3-8h5',
    done:'M4 12l5 5L20 6', pause:'M8 5v14 M16 5v14', play:'M6 4v16l13-8z',
    person:'M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 20a8 7 0 0 1 16 0',
  };
  const glyph = (key,size=18) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[key]}"/></svg>`;
  const statuses = {active:'在岗',running:'运行中',registered:'已登记进行中',executing:'执行中',pending:'待处理',queued:'排队中',
    handoff:'待接管',completed:'已完成',approval:'待审批',blocked:'受阻',paused:'已暂停',unknown:'待核对',
    cancelled:'已取消',accepted:'已验收',failed:'失败',planned:'已规划',submitted:'已提交',open:'已登记',
    assigned:'已分配',created:'已创建',succeeded:'已完成',rejected:'已退回',idle:'空闲',unavailable:'不可读',
    reviewing:'复核中',waiting:'等待中',working:'执行中',closed:'已关闭',draft:'草稿'};
  const stages = {accepted:'新主控已接管',frozen:'原主控已停写',transferred:'交付已回读',released:'原主控已恢复'};
  const kinds = {stalled:'疑似停滞',quota:'额度',permission:'权限',transfer:'交接',approval:'审批',
    execution:'执行',blocked:'阻塞',review:'复核',link:'关联记录'};
  const filters = {project:'', task:'', node:'', by:'project', severity:'', kind:'', idle:'60'};
  const now = () => Date.now();
  const stamp = value => value && Number.isFinite(Date.parse(value)) ? date(value) : '时间未知';
  const fmt = n => Number.isSafeInteger(n) ? n.toLocaleString('en-US') : '—';
  const short = id => !id ? '未登记' : id.startsWith('/') ? id : id.slice(0,8);
  const active = t => ['running','executing','active','working','reviewing'].includes(t.status);
  const closed = t => ['completed','cancelled','closed'].includes(t.status);
  const key = t => JSON.stringify([t.p.id,t.id]);
  const newest = (a,b) => (Date.parse(b.at)||0)-(Date.parse(a.at)||0);
  function meterTone(t,n,threshold) {
    return n>=threshold?'rose':n>=t?.p.contextPolicy?.warn?'gold':'mint';
  }
  const norm = value => Math.min(100,Math.max(0,Number(value)||0));
  const percent = reading => reading ? 100*reading.used/reading.window : null;
  const reading = t => t?.monitoring.lastReading;
  const jump = (page,label) => `<button class="op-link" data-page="${page}">${label}${glyph('next',14)}</button>`;
  const open = (t,label='任务详情') => `<button class="op-link" data-op-open="${esc(t.id)}" data-pid="${esc(t.p.id)}">${label}${glyph('next',14)}</button>`;
  const empty = msg => `<div class="op-empty">${msg}</div>`;
  const box = (title,content,extra='',cls='') => `<section class="op-box ${cls}"><div class="op-head"><h2>${title}</h2>${extra}</div>${content}</section>`;
  const pill = status => {
    const tone = active({status}) ? 'mint' : ['failed','blocked','unknown','unavailable','rejected'].includes(status) ? 'rose'
      : ['approval','paused','handoff','waiting'].includes(status) ? 'gold' : ['accepted','completed','succeeded'].includes(status) ? 'blue' : 'gray';
    return `<span class="op-pill ${tone}">${esc(statuses[status] || statusText[status] || status || '未知')}</span>`;
  };
  function select(field,label,items) {
    return `<select data-op-field="${field}" aria-label="${label}">${items.map(([value,text]) =>
      `<option value="${esc(value)}"${value===filters[field]?' selected':''}>${esc(text)}</option>`).join('')}</select>`;
  }
  function span(start,end) {
    const seconds = Math.floor(((end ? Date.parse(end) : now())-Date.parse(start))/1000);
    if (!Number.isFinite(seconds) || seconds<0) return '未知';
    const h = Math.floor(seconds/3600), m = Math.floor(seconds%3600/60);
    return (h ? h+' 小时 ' : '') + (h || m ? m+' 分' : seconds+' 秒');
  }
  function gauge(value,threshold,tone='') {
    if (value===null) return '<span class="op-na">暂无读数</span>';
    const n=norm(value), mark=Number.isFinite(threshold);
    return `<svg class="op-gauge ${tone || (mark && n>=threshold?'rose':'mint')}" viewBox="0 0 100 8" preserveAspectRatio="none" role="img" aria-label="占比 ${n.toFixed(1)}%${mark?'，阈值 '+threshold+'%':''}">
      <rect x="0" y="1" width="100" height="6" rx="3" fill="#e9edf3"/><rect x="0" y="1" width="${n}" height="6" rx="3" fill="currentColor"/>
      ${mark?`<path d="M${norm(threshold)} 0v8" stroke="#495165" stroke-width="1.5" vector-effect="non-scaling-stroke"/>`:''}</svg>`;
  }
  function snapshot(s) {
    const projects = s.projects.filter(p=>!filters.project || p.id===filters.project);
    const rows = projects.flatMap(p=>p.ops.map(t=>({...t,p})))
      .sort((a,b)=>Number(active(b))-Number(active(a)) || (Date.parse(b.updated)||0)-(Date.parse(a.updated)||0));
    const transfers = rows.flatMap(t=>t.transfers.map((item,index)=>({...item,t,
      historical:index<t.transfers.length-1}))).sort(newest);
    const usage = rows.flatMap(t=>t.usage.map(item=>({...item,t})));
    const alerts = rows.flatMap(t=>{
      const items = t.alerts.map(item=>({...item,t,p:t.p}));
      for (const item of items) {
        if (item.kind==='transfer' && item.title==='主控已停写' && now()-Date.parse(item.at)>=Number(filters.idle)*60000) {
          item.title='接管超时待核实';
          item.detail='停写后 '+span(item.at)+' 未收到接管回执，请检查原任务的审批和接管结果';
          item.level='error';
        }
      }
      const held = t.p.sourcePaused || t.p.status==='paused' || (!t.p.linked && s.paused);
      if (!held && active(t) && now()-Date.parse(t.updated)>=Number(filters.idle)*60000)
        items.push({kind:'stalled',level:'warn',title:'疑似停滞',detail:'已 '+span(t.updated)+' 无新记录，请核对宿主是否仍在工作',at:t.updated,t,p:t.p});
      return items;
    });
    for (const p of projects) if (p.unavailable)
      alerts.push({p,kind:'link',level:'error',title:'只读记录不可用',detail:'请核对关联目录与记录库。该项目未计入统计。'});
    alerts.sort((a,b)=>Number(b.level==='error')-Number(a.level==='error') || newest(a,b));
    return {s,projects,rows,transfers,usage,alerts};
  }
  function metric(icon,tone,title,value,note,page) {
    return `<button class="op-kpi" data-page="${page}"><span><small>${title}</small><strong>${value}</strong></span>
      <i class="op-icon ${tone}">${glyph(icon,21)}</i><small>${note}</small></button>`;
  }
  function issue(a,brief=false) {
    const repair=a.t?.repairs?.find(r=>r.job===a.job);
    const canResolve=!brief && !state.readonly && !state.demo && !a.p.linked && !a.p.unavailable && repair?.choices?.length;
    const resolve=canResolve?`<button class="op-link" data-op-resolve="${esc(repair.job)}"
      data-op-resolve-project="${esc(a.p.id)}" data-op-resolve-root="${esc(a.t.id)}">登记后续修复</button>`:'';
    return `<div class="op-item"><i class="op-icon ${a.level==='error'?'rose':'gold'}">${glyph(a.level==='error'?'issue':'alerts',16)}</i>
      <div><strong>${esc(a.title)}</strong><small>${esc(a.p.name)}${brief || !a.t?'':' · '+esc(a.t.title)}</small>
      ${brief?'':`<p>${esc(a.detail)}</p>`}</div><div class="op-end"><time>${stamp(a.at)}</time>${resolve}${!brief && a.t?open(a.t):''}</div></div>`;
  }
  function event(x,brief=false) {
    const success = ['accepted','transferred'].includes(x.stage);
    return `<div class="op-event ${success?'mint':'blue'}"><i>${glyph(success?'done':'timeline',14)}</i>
      <div><strong>${esc(stages[x.stage] || '交接更新')}</strong><time>${stamp(x.at)}</time>
      <small>${esc(x.t.p.name)} · ${esc(x.t.title)}</small>
      <p>${esc(x.trigger?x.trigger+' · '+x.reason:x.reason)}${x.percent!=null?' · '+x.percent+'%':''}${brief?'':' · 剩余次数 '+fmt(x.remaining)}</p>
      ${brief?'':`<div class="op-row"><span>原主控</span><code title="${esc(x.source)}">${esc(short(x.source))}</code><span>→</span>
      <span>${x.stage==='released'?'恢复':'接管方'}</span><code title="${esc(x.target)}">${x.target?esc(short(x.target)):x.stage==='frozen'?(x.historical?'停写时未指定':'待接管'):'未登记'}</code>${open(x.t)}</div>`}</div></div>`;
  }
  function projectRow(p,rows) {
    const t = rows.find(active) || rows.find(t=>!closed(t)) || rows[0], last = reading(t), pct = percent(last);
    const status = p.unavailable?'unavailable':p.sourcePaused || p.status==='paused'?'paused':t?.status || 'idle';
    return `<button class="op-project" data-op-project="${esc(p.id)}"><span><strong>${esc(p.name)}</strong>
        <small>${p.linked?'只读 · ':''}${esc(t?.title || (p.unavailable?'无法读取':'暂无任务'))}</small></span>${pill(status)}
      <span class="op-mini">${gauge(pct,last?.threshold,meterTone(t,pct,last?.threshold))}${last?`<b>${pct.toFixed(1)}%</b>`:''}</span>
      <span>${p.unavailable?'—':rows.reduce((n,r)=>n+r.agents.filter(a=>a.role!=='turn' && active(a)).length,0)}</span>${glyph('next',15)}</button>`;
  }
  function dashboard({projects,rows,transfers,usage,alerts,s}) {
    const live = rows.filter(active), agents=rows.flatMap(t=>t.agents).filter(a=>a.role!=='turn'), count=agents.filter(active).length;
    const moves = transfers.filter(x=>x.stage==='accepted').length;
    const values = aggregate(usage,'model');
    const message = !projects.length ? empty('还没有项目。添加本机项目或只读关联，开始查看任务进展。'+jump('home','项目管理')) : '';
    return (s.paused?`<div class="op-note">已暂停本机新派发${jump('watch','查看控制记录')}</div>`:'')+
      `<div class="op-metrics">${metric('projects','blue','监控项目',projects.length,projects.filter(p=>p.linked).length+' 个只读关联','home')}
      ${metric('pulse','mint','运行任务',live.length,'共 '+rows.length+' 个任务','watch')}
      ${metric('agents','violet','活跃子 Agent',count,'已登记 '+agents.length+' 个分工','agents')}
      ${metric('timeline','rose','主控接管',moves,'累计 '+transfers.length+' 条交接记录','timeline')}</div>`+
      `<div class="op-grid">${box('项目运行状态',message || `<div class="op-project op-label"><span>项目 / 当前任务</span><span>状态</span><span>最近上下文</span><span>在岗</span><span></span></div>`+
        projects.map(p=>projectRow(p,rows.filter(t=>t.p===p))).join(''),jump('meter','查看上下文'))}
      ${box('异常提醒 <em>'+alerts.length+'</em>',alerts.slice(0,3).map(a=>issue(a,true)).join('') || empty('当前没有告警'),jump('alerts','查看全部'))}
      ${box('最近交接',transfers.slice(0,3).map(x=>event(x,true)).join('') || empty('尚无交接记录'),jump('timeline','时间线'))}
      ${box('Token 分布',values.length?`<div class="op-distribution"><small>已知非缓存总量</small><strong>${fmt(sum(usage,'total'))}</strong>${values.slice(0,4).map((g,i)=>
        `<div class="op-row"><b>${esc(g.label)}</b><span>${fmt(g.total)}</span></div>${gauge(g.total==null?null:g.total/Math.max(1,sum(usage,'total'))*100,null,['blue','mint','violet','gold'][i])}`).join('')}</div>`:empty('未收到计量回执'),jump('tokens','用量明细'))}</div>`;
  }

  function meter({rows}) {
    if (!rows.length) return empty('还没有任务读数。接入任务后，这里会显示最近有效的上下文占用。');
    return `<div class="op-pair">${rows.map(t=>{
      const {context:c,lastReading:r,transfer:h}=t.monitoring, pref=t.p.contextPolicy;
      const threshold=r?.threshold ?? pref.at, n=percent(r);
      const old = r && (c?.action==='unavailable' || (c && (!c.window || c.at!==r.at)) || (r.owner && t.owner && r.owner!==t.owner) ||
        (h && Date.parse(h.at)>Date.parse(r.at)));
      const left = r && Number.isFinite(threshold) ? Math.ceil(r.window*threshold/100)-r.used : null;
      const goal = pref.mode==='auto'?'自动换聊':'交接确认';
      const message = !r ? '暂无有效读数' : old || closed(t) ? '历史读数' : pref.mode==='off' ? '监测已关闭'
        : pref.mode==='notice' ? '仅提醒，不自动换聊' : left===null ? '阈值未知' : left>0 ? '距'+goal+'阈值还差 '+fmt(left)+' Token' : '已达到'+goal+'阈值';
      const reason = {below:'低于提醒阈值',notice:'仅提醒',confirm:'等待确认',permission:'没有建聊许可',
        unavailable:'读数不可核实',checkpoint:'待核实交接条件',ready:'待核实交接条件',finish:'可直接收尾',
        inflight:'在途工作未回收',changed:'版本或读数已变化',approval:'审批未决',policy:'偏好已变化',
        stopped:'任务已停写',limit:'没有剩余次数',frozen:'已停写'};
      return box(esc(t.p.name),`<div class="op-content">
        <div class="op-row"><b>${esc(t.title)}</b>${pill(t.status)}</div>
        <div class="op-value"><strong>${r?n.toFixed(1)+'%':'—'}</strong><span>${esc(message)}</span></div>
        ${gauge(n,threshold,meterTone(t,n,threshold))}<div class="op-row"><small>${r?fmt(r.used)+' / '+fmt(r.window)+' Token':'尚未取得样本'}</small>
        <small>${r?'采样时':'设置'}阈值 ${fmt(threshold)}%</small></div>
        <dl class="op-facts"><dt>最后有效读数</dt><dd>${r?stamp(r.observed_at||r.at):'无'}</dd>
        <dt>当前项目偏好</dt><dd>${esc(modes[pref.mode])} · ${fmt(pref.at)}%</dd>
        <dt>最近检查</dt><dd>${c?esc(reason[c.reason] || (c.action==='unavailable'?'无法采样':'已检查')):'无'}</dd>
        <dt>剩余交接次数</dt><dd>${fmt(h && (c?.remaining==null || Date.parse(h.at)>=Date.parse(c.at))?h.remaining:c?.remaining)}</dd></dl></div>`,open(t));
    }).join('')}</div><p class="op-foot">按任务回执刷新。达到阈值后仍需满足交接条件、审批和剩余次数要求。</p>`;
  }

  // Each column follows a dependency tier. Resolve only known edges and bound malformed cycles.
  function layout(list) {
    const byId=new Map(list.map(n=>[n.id,n])), layers=[[list[0]]], pending=new Set(list.slice(1));
    while (pending.size) {
      const ready = [...pending].filter(n=>n.depends.every(id=>!pending.has(byId.get(id))));
      if (!ready.length) { layers.push([...pending]); break; }
      layers.push(ready);
      for (const n of ready) pending.delete(n);
    }
    const height=24+Math.max(...layers.map(col=>col.length))*110;
    layers.forEach((col,i)=>col.forEach((n,j)=>{
      n.x=18+240*i; n.y=(height-col.length*110)/2+110*j+10;
    }));
    const wires=[];
    for (const n of list.slice(1)) {
      const parents=n.depends.length?n.depends.map(id=>byId.get(id)).filter(Boolean):[list[0]];
      for (const p of parents) if (p.x<n.x) {
        const x=p.x+184, y=p.y+42, end=n.y+42;
        wires.push(`<path d="M${x} ${y} C${x+30} ${y} ${n.x-30} ${end} ${n.x-4} ${end}"/><path d="M${n.x-10} ${end-4}l6 4-6 4"/>`);
      }
    }
    return {width:layers.length*240-20,height,wires:wires.join('')};
  }
  function agents({rows}) {
    if (!rows.length) return empty('暂无可查看的任务。');
    const t=rows.find(r=>key(r)===filters.task) || rows.find(r=>r.agents.length) || rows[0];
    filters.task=key(t);
    const lead = {id:'',title:'主控',thread:t.owner,status:t.status,depends:[],started:t.started,updated:t.updated};
    const list=[lead,...t.agents.map(a=>({...a}))], chosen=list.find(n=>n.id===filters.node) || lead;
    const graph=layout(list);
    const diagram=`<div class="op-canvas" tabindex="0" aria-label="主控及任务依赖图，选择节点查看详情">
      <svg width="${graph.width}" height="${graph.height}" xmlns="http://www.w3.org/2000/svg">
      <g stroke="#96a6bf" fill="none" stroke-width="1.6">${graph.wires}</g>
      ${list.map(n=>`<foreignObject x="${n.x}" y="${n.y}" width="184" height="84">
        <button class="op-node" data-op-node="${esc(n.id)}" aria-pressed="${n===chosen}" title="${esc(n.title)}">
        <b>${glyph(n===lead?'agents':'person',16)}<span>${esc(n.title)}</span></b>
        <span>${pill(n.status)}<code>${esc(short(n.thread))}</code></span></button></foreignObject>`).join('')}</svg></div>`;
    const deps=chosen.depends.map(id=>list.find(n=>n.id===id)?.title || '未识别的分工');
    const detail=`<div class="op-content"><div class="op-row"><b>${esc(chosen.title)}</b>${pill(chosen.status)}</div>
      <dl class="op-facts"><dt>对话标识</dt><dd>${esc(chosen.thread || '未登记')}</dd>
      <dt>模型</dt><dd>${esc(chosen.model || (chosen.requested?'登记偏好 · '+chosen.requested:'未收到宿主回执'))}</dd>
      <dt>前置分工</dt><dd>${esc(deps.join('、') || (chosen.inferred?'未登记':'无'))}</dd>
      <dt>最近进展</dt><dd>${stamp(chosen.updated)}</dd></dl></div>`;
    return `<div class="op-options">${select('task','协作任务',rows.map(r=>[key(r),r.p.name+' · '+r.title]))}${open(t)}</div>`+
      box('协作拓扑',diagram+detail,`<small>${t.agents.filter(n=>n.role!=='turn').length} 个分工 · ${t.agents.filter(n=>n.role==='turn').length} 个独立执行线程</small>`)+
      '<p class="op-foot">从主控引出的连线表示任务归属，分工之间仅显示已登记的依赖。点击节点查看详情，主控状态沿用任务状态。</p>';
  }
  function timeline({transfers}) {
    return box('主控变更',transfers.map(x=>event(x)).join('') || empty('尚无交接记录。'),
      `<small>共 ${transfers.length} 条 · 最新在前</small>`);
  }
  function watch({s,rows,alerts}) {
    const {paused,history}=s.control;
    const enabled=s.canControl && s.projects.some(p=>!p.linked && ['active','paused'].includes(p.status));
    const action=paused?'恢复派发':'暂停派发';
    const note=s.demo?'演示操作只写入样例记录。':'';
    const head=`<div class="op-console"><i class="op-icon ${paused?'gold':'mint'}">${glyph(paused?'pause':'pulse',24)}</i>
      <div><strong>本机全局派发 · ${paused?'已暂停':'开放中'}</strong>
      <p>${note}影响全部本机项目的新派发。不终止在途回合，不改变关联项目和单独暂停的状态。待接管任务可能需要重新核实授权。</p></div>
      <button class="primary" id="opSwitch" ${enabled?'':'disabled'}>${glyph(paused?'play':'pause',16)}${action}</button></div>`;
    const jobs=rows.filter(t=>!closed(t)).map(t=>`<div class="op-item"><div><strong>${esc(t.title)}</strong>
      <small>${esc(t.p.name)} · 最近记录 ${stamp(t.updated)}</small></div>
      <div class="op-end">${pill(t.status)}<small>${t.runningSince?'本次运行 '+span(t.runningSince):t.registeredSince?'登记后 '+span(t.registeredSince):'已历时 '+span(t.started)}</small></div>${open(t)}</div>`).join('');
    const log=history.slice().reverse().map(h=>`<div class="op-item"><div><strong>${h.paused?'暂停派发':'恢复派发'}</strong>
      <small>${esc(h.reason)}</small></div><time>${stamp(h.at)}</time></div>`).join('');
    return head+box('未结束任务',jobs || empty('没有未结束的任务'),'<small>宿主运行与登记状态分别显示，任务历时包含等待</small>')+
      `<div class="op-pair">${box('全局操作记录',log || empty('暂无人工暂停或恢复记录'))}
      ${box('异常记录',alerts.map(a=>issue(a,true)).join('') || empty('暂无异常'),jump('alerts','异常中心'))}</div>`;
  }
  function sum(items,field) {
    const known=items.map(i=>i[field]).filter(Number.isSafeInteger);
    return known.length?known.reduce((a,b)=>a+b,0):null;
  }
  function aggregate(usage,by) {
    const groups = new Map();
    for (const u of usage) {
      const p=u.t.p, agent=u.thread || u.request;
      const [id,label] = {project:[p.id,p.name],model:[u.model,u.model || '模型未知'],
        task:[key(u.t),p.name+' · '+u.t.title],agent:[JSON.stringify([p.id,agent]),u.agent+' · '+short(agent)]}[by];
      if (!groups.has(id)) groups.set(id,{label,items:[]});
      groups.get(id).items.push(u);
    }
    return [...groups.values()].map(g=>({...g,total:sum(g.items,'total')})).sort((a,b)=>(b.total??-1)-(a.total??-1));
  }
  function tokens({usage}) {
    const groups=aggregate(usage,filters.by), missing=usage.filter(u=>u.total==null).length;
    const fields={total:'已知非缓存 Token',input:'未缓存输入',output:'输出',cached:'缓存输入'};
    const groupLabels={project:'项目',model:'模型',agent:'Agent',task:'任务'};
    const tabs=`<div class="op-tabs">${Object.entries(groupLabels).map(([v,label])=>
      `<button data-op-by="${v}" aria-pressed="${filters.by===v}">${label}</button>`).join('')}</div>`;
    const values=`<div class="op-metrics">${Object.entries(fields).map(([v,label])=>
      `<div class="op-kpi"><span><small>${label}</small><strong>${fmt(sum(usage,v))}</strong></span></div>`).join('')}</div>`;
    const table=`<div class="op-table"><table><thead><tr><th>${groupLabels[filters.by]}</th><th>请求</th><th>未缓存输入</th><th>输出</th><th>缓存输入</th><th>非缓存总量</th></tr></thead>
      <tbody>${groups.map(g=>`<tr><td>${esc(g.label)}${g.total!=null?gauge(100*g.total/Math.max(1,groups[0].total),null,'blue'):''}</td>
      <td>${g.items.length}</td><td>${fmt(sum(g.items,'input'))}</td><td>${fmt(sum(g.items,'output'))}</td>
      <td>${fmt(sum(g.items,'cached'))}</td><td><b>${fmt(g.total)}</b></td></tr>`).join('')}</tbody></table></div>`;
    return values+box('用量明细',groups.length?table:empty('尚无可归属的计量记录'),tabs)+
      `<p class="op-foot">共 ${usage.length} 条请求，${usage.filter(u=>u.hasTurn).length} 条已绑定回合，${missing} 条总量未知。仅合计已知字段，缓存输入单列。Agent 按对话汇总，缺少对话标识时按请求分列。未上报的宿主用量无法计入。</p>`;
  }
  function alerts({alerts}) {
    const filtered=alerts.filter(a=>(!filters.kind || a.kind===filters.kind) && (!filters.severity || a.level===filters.severity));
    const options=`<div class="op-options">${select('kind','异常类型',[['','全部类型'],...Object.entries(kinds)])}
      ${select('severity','严重程度',[['','全部级别'],['warn','提醒'],['error','错误']])}
      ${select('idle','停滞提醒时长',['15','30','60','120','240'].map(n=>[n,'无更新 ≥ '+n+' 分钟']))}</div>`;
    return options+box('需要核对',filtered.map(a=>issue(a)).join('') || empty('当前筛选下没有告警'),
      `<small>${filtered.length} 条 · 错误优先</small>`)+'<p class="op-foot">长时间没有新记录可能是正常等待。停滞提醒仅供排查，不会自动中断任务。</p>';
  }

  function render(section,s) {
    const enabled=has(section);
    $('demoBadge').hidden=!s.demo;
    $('opsToolbar').hidden=$('opsRoom').hidden=!enabled;
    if (enabled && !s.projects.some(p=>p.id===filters.project)) filters.project='';
    const data=enabled?snapshot(s):null;
    update('opsNav',Object.entries(names).map(([id,label])=>`<button data-page="${id}" aria-current="${id===section}">
      ${glyph(id)}${label}${id==='alerts' && data?.alerts.length?'<em>'+data.alerts.length+'</em>':''}</button>`).join(''));
    if (!enabled) return;
    update('opsToolbar',select('project','监控项目',[['','全部项目'],...s.projects.map(p=>[p.id,p.name])]));
    const room=$('opsRoom'), previous=room.dataset.page, focus=document.activeElement;
    const restore=previous===section && room.contains(focus)?focus:null;
    const canvas=room.querySelector('.op-canvas');
    const html=({monitor:dashboard,meter,agents,timeline,watch,tokens,alerts})[section](data);
    update('opsRoom',html);
    room.dataset.page=section;
    if (previous!==section) {
      const current=$('opsNav').querySelector('[aria-current=true]');
      if (current && compactRail.matches) $('opsNav').scrollLeft=current.offsetLeft-$('opsNav').offsetLeft;
    }
    if (canvas && !canvas.isConnected && section==='agents') {
      const next=room.querySelector('.op-canvas');
      if (next) next.scrollTo(canvas.scrollLeft,canvas.scrollTop);
    }
    if (restore && !restore.isConnected) {
      const attr=[...restore.attributes].find(a=>a.name.startsWith('data-op-'));
      if (attr) [...room.querySelectorAll('['+attr.name+']')].find(b=>b.getAttribute(attr.name)===attr.value)?.focus({preventScroll:true});
      else if (restore.id) $(restore.id)?.focus({preventScroll:true});
    }
  }
  function control(s) {
    const {revision,paused}=s.control;
    const p=s.projects.find(p=>!p.linked && ['active','paused'].includes(p.status));
    if (!s.canControl || !p) return;
    const label=paused?'恢复派发':'暂停派发';
    modal(label,`<p>${s.demo?'演示数据 · ':''}本次操作作用于全部本机项目。${paused?'仅解除全局暂停，不会启动回合或恢复单独暂停的项目。':'阻止新派发，正在执行的回合将继续。'}</p><p>暂停和恢复都会更新控制版本。已有交接可能保持停写，恢复后请在原任务核实授权和接管状态。</p>
      <label class="field">操作原因<input id="opReason" maxlength="1200" placeholder="填写原因，留作操作记录" autocomplete="off"></label>
      <div class="actions"><button id="opConfirm" class="primary">确认${label}</button></div>`);
    $('opReason').focus();
    $('opConfirm').onclick=()=>act(async()=>{
      const reason=$('opReason').value.trim();
      if (!reason) throw Error('请填写本次操作的原因。');
      await request('run-control',{action:paused?'resume':'pause',project_id:p.id,revision,reason});
      $('modal').close();
      await refresh();
      notify('已'+label);
    });
  }
  function resolveJob(s,project,root,job) {
    const p=s.projects.find(p=>p.id===project), t=p?.ops.find(t=>t.id===root);
    const repair=t?.repairs?.find(r=>r.job===job);
    if (s.readonly || s.demo || !p || p.linked || p.unavailable || !repair?.choices?.length) return;
    modal('登记后续修复',`<p>核实后续回合确实解决原事项后登记关联。</p>
      <label class="field">已验收的修复回合<select id="opRepair"><option value="">请选择</option>
      ${repair.choices.map(c=>`<option value="${esc(c.id)}">${esc(c.label)}</option>`).join('')}</select></label>
      <label class="field">原因与可核对的依据<input id="opReason" maxlength="1200" autocomplete="off"></label>
      <div class="actions"><button id="opConfirm" class="primary">确认登记</button></div>`);
    $('opRepair').focus();
    $('opConfirm').onclick=()=>act(async()=>{
      const choice=$('opRepair').value, reason=$('opReason').value.trim();
      if (!repair.choices.some(c=>c.id===choice) || !reason) throw Error('请选择已验收的修复回合并填写原因。');
      await request('local',{action:'resolve-job',project_id:p.id,task_id:repair.task,job:repair.job,
        repair:choice,reason,request_id:crypto.randomUUID()});
      $('modal').close();
      await refresh();
      notify('已登记后续修复');
    });
  }
  function handle(b,section,s) {
    if (!has(section)) return false;
    const d=b.dataset;
    if (d.opResolve) resolveJob(s,d.opResolveProject,d.opResolveRoot,d.opResolve);
    else if (b.id==='opSwitch') control(s);
    else if (d.opOpen) openTask(d.pid,d.opOpen,false,{group:'all'});
    else if (d.opProject) refresh(d.opProject,null,true,'overview',true);
    else if (d.opNode!=null || d.opBy) {
      if (d.opBy) filters.by=d.opBy;
      else filters.node=d.opNode;
      render(section,s);
    } else return false;
    return true;
  }
  document.addEventListener('change',e=>{
    const field=e.target.dataset.opField;
    if (!field || !Object.hasOwn(filters,field) || !has(section)) return;
    filters[field]=e.target.value;
    if (field==='project') filters.task='';
    if (field==='project' || field==='task') filters.node='';
    render(section,state);
  });
  return {names,has,render,handle};
})();
