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
    issued:'已分工',returned:'已交回',stopped:'已停止',starting:'启动中',interrupted:'已中断',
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
  function select(field,label,items,current=filters[field]) {
    return `<select data-op-field="${field}" aria-label="${label}">${items.map(([value,text]) =>
      `<option value="${esc(value)}"${value===current?' selected':''}>${esc(text)}</option>`).join('')}</select>`;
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
  function snapshot(s, scoped=false) {
    const projects = s.projects.filter(p=>scoped ? p.id===s.project : !filters.project || p.id===filters.project);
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
      <span>${p.unavailable?'—':rows.reduce((n,r)=>n+r.agents.filter(active).length,0)}</span>${glyph('next',15)}</button>`;
  }
  function dashboard({projects,rows,transfers,usage,alerts,s}) {
    const live = rows.filter(active), agents=rows.flatMap(t=>t.agents), count=agents.filter(active).length;
    const moves = transfers.filter(x=>x.stage==='accepted').length;
    const values = aggregate(usage,'model');
    const message = !projects.length ? empty('还没有项目。添加本机项目或只读关联，开始查看任务进展。'+jump('home','项目管理')) : '';
    return globalControls(s,true)+
      `<div class="op-metrics">${metric('projects','blue','监控项目',projects.length,projects.filter(p=>p.linked).length+' 个只读关联','home')}
      ${metric('pulse','mint','运行任务',live.length,'共 '+rows.length+' 个任务','watch')}
      ${metric('agents','violet','活跃 Agent',count,'不含主控 · 共 '+agents.length+' 个节点','agents')}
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
      const old = isHistorical(t);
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
    const lines=Math.max(...list.map(n=>Math.ceil(n.displayModel.length/14)));
    const w=266, h=142+19*(lines-1), pitch=h+16;
    const height=20+Math.max(...layers.map(col=>col.length))*pitch;
    layers.forEach((col,i)=>col.forEach((n,j)=>{
      n.x=16+(w+54)*i; n.y=(height-col.length*pitch)/2+pitch*j+8;
      if (n===list[0]) n.y=Math.min(n.y,18+pitch);
    }));
    const wires=[];
    for (const n of list.slice(1)) {
      const parents=n.depends.length?n.depends.map(id=>byId.get(id)).filter(Boolean):[list[0]];
      for (const p of parents) if (p.x<n.x) {
        const x=p.x+w, y=p.y+h/2, end=n.y+h/2;
        wires.push(`<path d="M${x} ${y} C${x+30} ${y} ${n.x-30} ${end} ${n.x-4} ${end}"/><path d="M${n.x-10} ${end-4}l6 4-6 4"/>`);
      }
    }
    return {width:layers.length*(w+54)-22,height,w,h,wires:wires.join('')};
  }
  function modelInfo(n) {
    const value=n.model || n.sessionModel || n.requested;
    const source=n.model?'执行模型':n.sessionModel?'会话模型':!n.requested?'模型':
      n.role==='execution'?'预设模型':n.role==='turn'?'请求模型':'登记模型';
    return {source,displayModel:value && Object.hasOwn(models,value)?models[value]:value || '未上报'};
  }
  function topologyNode(n,lead,selected,g) {
    const hint=[n.title,n.thread].filter(Boolean).join(' · ');
    const caption=n.title===n.roleLabel || n.title==='执行回合' ? short(n.thread) : n.title;
    return `<foreignObject x="${n.x}" y="${n.y}" width="${g.w}" height="${g.h}">
      <button class="op-node" data-op-node="${esc(n.id)}" aria-pressed="${selected}" title="${esc(hint)}">
        <span class="node-heading"><b><i aria-hidden="true">${glyph(lead?'agents':'person',16)}</i>${esc(n.roleLabel)}</b>${pill(n.status)}</span>
        <span class="node-name">${esc(caption)}</span>
        <span class="node-field"><span>协作类型</span><strong>${esc(n.mode)}</strong></span>
        <span class="node-field"><span>${n.source}</span><strong class="node-model">${esc(n.displayModel)}</strong></span>
      </button></foreignObject>`;
  }
  // In a project, follow current work until the user explicitly pins a task.
  // Keep the cross-project monitor's selection independent.
  let topology='';
  function ranked(rows) {
    const rank=t=>active(t) || t.agents.some(active) ? 2 :
      ['registered','queued','starting','handoff','approval'].includes(t.status) ? 1 : closed(t) ? -1 : 0;
    return [...rows].sort((a,b)=>rank(b)-rank(a) || (Date.parse(b.updated)||0)-(Date.parse(a.updated)||0));
  }
  function team(s) {
    const p=choice(s);
    return agents({rows:ranked((p?.ops || []).map(t=>({...t,p}))), scoped:true, pinned:s.teamTask});
  }
  function agents({rows,scoped,pinned}) {
    if (!rows.length) {
      topology='';
      return empty(scoped?'本项目暂无任务。开始协作后，分工和状态会自动显示在这里。':'暂无可查看的任务。');
    }
    const t=scoped ? rows.find(r=>r.id===pinned) || rows[0] :
      rows.find(r=>key(r)===filters.task) || rows.find(r=>r.agents.length) || rows[0];
    if (!scoped) filters.task=key(t);
    const identity=JSON.stringify([!!scoped,t.p.id,t.id]);
    if (topology!==identity) filters.node='';
    topology=identity;
    const lead = {id:'',roleLabel:'主控',title:t.title,thread:t.owner,status:t.status,depends:[],
      model:t.ownerModel,sessionModel:t.ownerSessionModel,collaboration:t.collaboration,started:t.started,updated:t.updated};
    const list=[lead,...t.agents.map(a=>({...a,id:a.nodeKey||a.id,depends:a.edges||a.depends}))];
    for (const n of list) {
      Object.assign(n,modelInfo(n));
      n.mode=[n.collaboration,t.profileLabel].filter(Boolean).join(' · ') || '任务协作';
      n.roleLabel ||= n.role==='turn'?'独立执行':'执行';
    }
    const chosen=list.find(n=>n.id===filters.node) || lead;
    filters.node=chosen.id;
    const graph=layout(list);
    const diagram=`<div class="op-canvas" tabindex="0" aria-label="主控及任务依赖图，选择节点查看详情">
      <svg width="${graph.width}" height="${graph.height}" xmlns="http://www.w3.org/2000/svg">
      <g stroke="#96a6bf" fill="none" stroke-width="1.6">${graph.wires}</g>
      ${list.map(n=>topologyNode(n,n===lead,n===chosen,graph)).join('')}</svg></div>`;
    const deps=chosen.depends.map(id=>list.find(n=>n.id===id)?.title || '未识别的分工');
    const detail=`<div class="op-content"><div class="op-row"><b>${esc([...new Set([chosen.roleLabel,chosen.title])].join(' · '))}</b>${pill(chosen.status)}</div>
      <dl class="op-facts"><dt>对话标识</dt><dd>${esc(chosen.thread || '未登记')}</dd>
      <dt>${chosen.source}</dt><dd>${esc(chosen.displayModel)}${chosen.requested && chosen.model && chosen.requested!==chosen.model?'（请求 '+esc(chosen.requested)+'）':''}</dd>
      <dt>前置分工</dt><dd>${esc(deps.join('、') || (chosen.inferred?'未登记':'无'))}</dd>
      <dt>最近进展</dt><dd>${stamp(chosen.updated)}</dd></dl></div>`;
    const picker=scoped ? select('teamTask','协作任务',[
      ['','自动跟随 · '+rows[0].title],
      ...rows.map(r=>[r.id,(statuses[r.status] || statusText[r.status] || '任务')+' · '+r.title])
    ],pinned || '') : select('task','协作任务',rows.map(r=>[key(r),r.p.name+' · '+r.title]));
    const counts=`${t.agents.filter(n=>n.role!=='turn').length} 个分工 · ${t.agents.filter(n=>n.role==='turn').length} 个独立执行线程`;
    return `<div class="op-options">${picker}${open(t)}</div>`+
      box('协作拓扑',diagram+detail,`<small>${scoped?'活跃 '+t.agents.filter(active).length+' · ':''}${counts}</small>`)+
      '<p class="op-foot">主控状态随任务更新。执行模型来自宿主回执，会话模型来自已核对的会话信息。登记、预设与请求模型仅供参考。</p>';
  }
  function timeline({transfers}) {
    return box('主控变更',transfers.map(x=>event(x)).join('') || empty('尚无交接记录。'),
      `<small>共 ${transfers.length} 条 · 最新在前</small>`);
  }
  const runTabs={watch:'无人值守',meter:'上下文',timeline:'交接时间线'};
  function projectPage(s,section) {
    const p=choice(s);
    if (!p || s.linkError || !p.ops) return '';
    if (section==='team') return team(s);
    const data=snapshot(s,true);
    if (section==='overview') return projectSummary(data,p);
    const tab=s.runTab, tabs=Object.entries(runTabs).map(([id,label])=>
      `<button data-op-tab="${id}" aria-pressed="${id===tab}">${glyph(id,16)}${label}</button>`).join('');
    return `<div class="op-options op-monitor"><nav class="op-tabs" aria-label="项目运行监控">${tabs}</nav>
      ${tab==='meter'?jump('settings','协作设置'):''}</div>`+
      (tab==='timeline'?timeline(data):tab==='meter'?meter(data):watch(data,p));
  }
  function isHistorical(t) {
    const {context:c,lastReading:r,transfer:h}=t.monitoring;
    return r && (closed(t) || t.status==='paused' || c?.action==='unavailable' ||
      (c && (!c.window || c.at!==r.at)) || (r.owner && t.owner && r.owner!==t.owner) ||
      (h && Date.parse(h.at)>Date.parse(r.at)));
  }
  function clock(start) {
    const elapsed=Date.now()-Date.parse(start);
    if (!Number.isFinite(elapsed) || elapsed<0) return '—';
    const sec=Math.floor(elapsed/1000);
    return [Math.floor(sec/3600),Math.floor(sec/60)%60,sec%60].map(n=>String(n).padStart(2,'0')).join(':');
  }
  function dispatchLabel(p) {
    if (p.linked) return p.sourcePaused?'原库已暂停 · 只读':'关联项目 · 只读';
    if (!p.dispatch) return '派发状态未知';
    if (p.dispatch.globalPaused) return p.dispatch.paused?'全局和项目均已暂停':'全局已暂停';
    return p.dispatch.paused?'项目已暂停':'项目派发开放';
  }
  function projectSummary({rows,s,transfers},p) {
    const ordered=ranked(rows), t=ordered[0], ongoing=ordered.filter(r=>!closed(r));
    const roster=ordered.flatMap(t=>t.agents), count=roster.filter(active).length;
    const r=reading(t), pct=percent(r);
    const running=ordered.filter(row=>row.runningSince).sort((a,b)=>Date.parse(a.runningSince)-Date.parse(b.runningSince));
    const time=running.length?clock(running[0].runningSince):'—';
    const tile=(symbol,tone,label,value,detail,target)=>
      `<button class="op-kpi" ${target}><span><small>${label}</small><strong>${esc(value)}</strong></span>
       <i class="op-icon ${tone}">${glyph(symbol,20)}</i><small>${esc(detail)}</small></button>`;
    const blocked=p.sourcePaused || p.dispatch?.globalPaused || p.dispatch?.paused;
    const metrics=`<div class="op-metrics op-brief">
      ${tile('projects','blue','未结束任务',ongoing.length,'共 '+rows.length+' 个任务','data-group="all"')}
      ${tile('agents','violet','活跃 Agent',count,'不含主控 · 共 '+roster.length+' 个节点','data-page="team"')}
      ${tile('meter',r?meterTone(t,pct,r.threshold):'gray','上下文',r?pct.toFixed(1)+'%':'—',r?(isHistorical(t)?'历史读数':'最近有效读数'):'暂无有效读数','data-op-tab="meter"')}
      ${tile('pulse',blocked?'gold':'mint','运行时长',time,running.length?'当前最长运行回合':'暂无运行回执','data-op-tab="watch"')}</div>`;
    const status=`<button class="op-dispatch ${blocked?'gold':p.linked?'gray':'mint'}" data-op-tab="watch">
      <span class="op-pill">${dispatchLabel(p)}</span>${glyph('next',14)}</button>`;
    if (!t) return metrics+box('当前任务',empty('暂无任务。任务登记后，协作进展会显示在这里。'),status);
    const current=s.tasks.find(a=>a.id===t.id);
    const focus=box(ongoing.length?'当前任务':'最近任务',
      `<div class="op-row"><b class="op-subject">${esc(t.title)}</b>${pill(t.status)}</div>
      <div class="op-row op-subline"><small>${esc(current?.attention || current?.working || t.profileLabel || t.collaboration)} · 更新于 ${stamp(t.updated)}</small>${open(t)}</div>`,
      status,'op-focus');
    const nodes=[{roleLabel:'主控',model:t.ownerModel,sessionModel:t.ownerSessionModel,status:t.status},
      ...[...t.agents].sort((a,b)=>Number(active(b))-Number(active(a)) || (Date.parse(b.updated)||0)-(Date.parse(a.updated)||0)).slice(0,4)];
    const members=nodes.map(n=>{
      const m=modelInfo(n);
      return `<div class="op-member"><span>${esc(n.roleLabel || '执行')}</span>
        <span><small>${m.source}</small>${esc(m.displayModel)}</span>${pill(n.status)}</div>`;
    }).join('');
    const activity=ordered.flatMap(row=>[
      {at:row.updated,title:row.title,label:statuses[row.status] || statusText[row.status] || '任务更新',row},
      ...row.agents.map(n=>({at:n.updated,title:n.title,label:(n.roleLabel || '执行')+' · '+(statuses[n.status] || '更新'),row}))
    ]).concat(transfers.map(x=>({at:x.at,title:x.t.title,label:stages[x.stage] || '主控交接',row:x.t})))
      .filter(a=>a.at).sort(newest).slice(0,4);
    const events=activity.map(a=>`<button class="op-activity" data-op-open="${esc(a.row.id)}" data-pid="${esc(p.id)}">
      <span>${esc(a.label)}</span><time>${stamp(a.at)}</time><strong title="${esc(a.title)}">${esc(a.title)}</strong></button>`).join('');
    return metrics+focus+`<div class="op-pair">${box('Agent 协作',members,jump('team','查看拓扑'))}
      ${box('最近活动',events || empty('暂无活动'),jump('task','任务列表'))}</div>`;
  }
  function projectControls(s,p) {
    const d=p.dispatch, held=d?.globalPaused || d?.paused || p.sourcePaused;
    const note=p.linked?'此项目为只读关联，请在原记录库控制派发。':
      d?.globalPaused?'全局暂停优先。请在运行总览恢复全局派发，项目单独暂停的状态会保留。':
      '仅影响当前项目的新派发。已运行的回合可继续，已暂停的任务需单独恢复。';
    const button=!d || p.linked || !s.canControl ? '' :
      `<button class="primary" id="projectSwitch" ${d.paused && d.globalPaused?'disabled':''}>
      ${glyph(d.paused?'play':'pause',16)}${d.paused?'恢复项目派发':'暂停项目派发'}</button>`;
    return `<div class="op-console"><i class="op-icon ${held?'gold':p.linked?'gray':'mint'}">${glyph(held?'pause':'pulse',22)}</i>
      <div><strong>${esc(p.name)} · ${dispatchLabel(p)}</strong><p>${note}</p></div>${button}</div>`;
  }
  function controlProject(s,p) {
    const d=p?.dispatch;
    if (!s.canControl || !d || p.linked || (d.paused && d.globalPaused)) return;
    const label=d.paused?'恢复项目派发':'暂停项目派发';
    modal(label,`<p>${s.demo?'演示数据 · ':''}本次只影响 <strong>${esc(p.name)}</strong>。</p>
      <p>${d.paused?'恢复新派发资格。已暂停的任务和待核实的授权仍需单独处理。':'阻止该项目开始新分工，已运行的回合可以继续交回结果。'}</p>
      <label class="field">操作原因<input id="opReason" maxlength="1200" autocomplete="off" placeholder="填写原因，留作项目记录"></label>
      <div class="actions"><button id="opConfirm" class="primary">确认${label}</button></div>`);
    $('opReason').focus();
    $('opConfirm').onclick=()=>act(async()=>{
      const reason=$('opReason').value.trim();
      if (!reason) throw Error('请填写本次操作的原因。');
      if (section!=='run' || state.project!==p.id || state.runTab!=='watch') throw Error('请在原项目重新确认。');
      await request('project-control',{action:d.paused?'resume':'pause',project_id:p.id,created_at:p.created_at,
        revision:d.revision,global_revision:d.globalRevision,reason});
      $('modal').close();
      await refresh();
      notify(p.name+' · 已'+label);
    });
  }
  function globalControls(s,compact=false) {
    const {paused}=s.control;
    const enabled=s.canControl && s.projects.some(p=>!p.linked && ['active','paused'].includes(p.status));
    const action=paused?'恢复全局派发':'暂停全局派发';
    const note=s.demo?'演示操作只写入样例记录。':'';
    return `<div class="op-console ${compact?'op-global':''}"><i class="op-icon ${paused?'gold':'mint'}">${glyph(paused?'pause':'pulse',21)}</i>
      <div><strong>本机全局派发 · ${paused?'已暂停':'开放中'}</strong>
      <p>${note}作用于全部本机项目，保留各项目的暂停状态。</p></div>
      ${compact?jump('watch','全局记录'):''}
      <button id="opSwitch" ${enabled?'':'disabled'}>${glyph(paused?'play':'pause',16)}${action}</button></div>`;
  }
  function watch({s,rows,alerts},p=null) {
    const history=p ? p.dispatch?.history || [] : s.control.history;
    const head=p ? projectControls(s,p) : globalControls(s);
    const jobs=rows.filter(t=>!closed(t)).map(t=>`<div class="op-item"><div><strong>${esc(t.title)}</strong>
      <small>${esc(t.p.name)} · 最近记录 ${stamp(t.updated)}</small></div>
      <div class="op-end">${pill(t.status)}<small>${t.runningSince?'本次运行 '+span(t.runningSince):t.registeredSince?'登记后 '+span(t.registeredSince):'已历时 '+span(t.started)}</small></div>${open(t)}</div>`).join('');
    const log=history.slice().reverse().map(h=>`<div class="op-item"><div><strong>${h.paused?'暂停派发':'恢复派发'}</strong>
      <small>${esc(h.reason || '未记录原因')}</small></div><time>${stamp(h.at)}</time></div>`).join('');
    const detail=rows.filter(t=>!closed(t));
    const info=p?`<small>运行中 ${detail.filter(active).length} · 活跃 Agent ${detail.flatMap(t=>t.agents).filter(active).length} · 待审批 ${detail.filter(t=>t.status==='approval').length} · 异常 ${alerts.length}</small>`:'<small>宿主运行与登记状态分别显示，任务历时包含等待</small>';
    return head+box('未结束任务',jobs || empty('没有未结束的任务'),info)+
      `<div class="op-pair">${box(p?'项目派发记录':'全局操作记录',log || empty(p?.linked?'派发记录请在原记录库查看。':'暂无人工暂停或恢复记录'))}
      ${box('异常记录',alerts.map(a=>issue(a,!p)).join('') || empty('暂无异常'),p?'':jump('alerts','异常中心'))}</div>`;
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
    const enabled=has(section), scoped=['team','overview','run'].includes(section);
    $('demoBadge').hidden=!s.demo;
    $('opsToolbar').hidden=!enabled;
    $('opsRoom').hidden=!enabled && !scoped;
    if (enabled && !s.projects.some(p=>p.id===filters.project)) filters.project='';
    const data=enabled?snapshot(s):null;
    update('opsNav',Object.entries(names).filter(([id])=>['monitor','tokens','alerts'].includes(id)).map(([id,label])=>`<button data-page="${id}" aria-current="${id===section || (id==='monitor' && ['meter','agents','watch','timeline'].includes(section))}">
      ${glyph(id)}${label}${id==='alerts' && data?.alerts.length?'<em>'+data.alerts.length+'</em>':''}</button>`).join(''));
    if (!enabled && !scoped) return;
    update('opsToolbar',scoped?'':select('project','监控项目',[['','全部项目'],...s.projects.map(p=>[p.id,p.name])]));
    const room=$('opsRoom'), previous=room.dataset.page, focus=document.activeElement;
    const restore=previous===section && room.contains(focus)?focus:null;
    const canvas=room.querySelector('.op-canvas'), prevKey=topology;
    const x=canvas?.scrollLeft, y=canvas?.scrollTop;
    const html=scoped ? projectPage(s,section) : ({monitor:dashboard,meter,agents,timeline,watch,tokens,alerts})[section](data);
    update('opsRoom',html);
    room.dataset.page=section;
    if (previous!==section) {
      const current=$('opsNav').querySelector('[aria-current=true]');
      if (current && compactRail.matches) $('opsNav').scrollLeft=current.offsetLeft-$('opsNav').offsetLeft;
    }
    if (canvas && !canvas.isConnected && prevKey===topology && (section==='agents' || scoped)) {
      const next=room.querySelector('.op-canvas');
      if (next) next.scrollTo(x,y);
    }
    if (restore && !restore.isConnected && (!restore.hasAttribute('data-op-node') || prevKey===topology)) {
      const attr=[...restore.attributes].find(a=>a.name.startsWith('data-op-'));
      if (attr) [...room.querySelectorAll('['+attr.name+']')].find(b=>b.getAttribute(attr.name)===attr.value)?.focus({preventScroll:true});
      else if (restore.id) $(restore.id)?.focus({preventScroll:true});
    }
  }
  function control(s) {
    const {revision,paused}=s.control;
    const p=s.projects.find(p=>!p.linked && ['active','paused'].includes(p.status));
    if (!s.canControl || !p) return;
    const label=paused?'恢复全局派发':'暂停全局派发';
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
    if (!has(section) && !['team','overview','run'].includes(section)) return false;
    const d=b.dataset;
    if (d.opTab && s.project) {
      if (section!=='run' || s.runTab!==d.opTab) refresh(s.project,null,false,'run',true,{runTab:d.opTab});
    }
    else if (b.id==='projectSwitch' && section==='run') controlProject(s,choice(s));
    else if (d.opResolve) resolveJob(s,d.opResolveProject,d.opResolveRoot,d.opResolve);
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
    if (field==='teamTask' && section==='team') {
      return refresh(state.project,e.target.value || null,false,'team',true);
    }
    if (!field || !Object.hasOwn(filters,field) || !has(section)) return;
    filters[field]=e.target.value;
    if (field==='project') filters.task='';
    if (field==='project' || field==='task') filters.node='';
    render(section,state);
  });
  return {names,has,render,handle};
})();
