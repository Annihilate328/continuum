'use strict';

// Local observations only. IDs from different linked ledgers never share a task key.
const ControlRoom = (() => {
  const names = {monitor:'运行总览', meter:'上下文', agents:'Agent 协作', timeline:'交接时间线',
    watch:'无人值守', alerts:'异常中心'};
  const has = key => Object.hasOwn(names,key);
  const paths = {
    monitor:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    meter:'M3 18a10 10 0 1 1 18 0H3z M12 14l5-6 M7 10l-1-1 M12 7V5 M18 14h2',
    agents:'M9 3h6v5H9z M3 16h6v5H3z M15 16h6v5h-6z M12 8v4 M6 16v-4h12v4',
    timeline:'M4 5v6h6 M4 11a8.7 8.7 0 1 1 2 7 M12 7v5l4 2',
    watch:'M20 14.5A9 9 0 0 1 9.5 4 9 9 0 1 0 20 14.5z M18 3v6 M15 6h6',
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
    reviewing:'复核中',waiting:'等待中',working:'执行中',closed:'已关闭',draft:'草稿',
    observed:'已发现',finished:'回合结束',transferred:'已交接'};
  const stages = {accepted:'新主控已接管',frozen:'原主控已停写',transferred:'交付已回读',released:'原主控已恢复'};
  const kinds = {stalled:'疑似停滞',quota:'额度',permission:'权限',transfer:'交接',approval:'审批',
    execution:'执行',blocked:'阻塞',review:'复核',link:'关联记录'};
  const filters = {project:'', task:'', node:'', severity:'', kind:'', idle:'60'};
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
      : ['approval','paused','handoff','waiting'].includes(status) ? 'gold' : ['accepted','completed','succeeded','finished','transferred'].includes(status) ? 'blue' : 'gray';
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
    return {s,projects,rows,transfers,alerts};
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
  function dashboard({projects,rows,transfers,alerts,s}) {
    const live = rows.filter(active), agents=rows.flatMap(t=>t.agents), count=agents.filter(active).length;
    const moves = transfers.filter(x=>x.stage==='accepted').length;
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
      </div>`;
  }

  const validWindow = r => Number.isSafeInteger(r?.used) && Number.isSafeInteger(r.window) &&
    r.window>0 && r.used>=0 && r.used<=r.window;
  function windowStats(r,source) {
    const field=(label,value)=>`<div><dt>${label}</dt><dd>${fmt(value)} Token</dd></div>`;
    return `<dl class="op-window-stats">${field('已用',r.used)}${field('剩余',r.window-r.used)}
      ${field('实际窗口',r.window)}<div><dt>来源</dt><dd>${esc(source)}</dd></div></dl>`;
  }
  function meter({rows,s},p) {
    const live=sessionMeter(p);
    if (!rows.length) return live || empty('还没有任务读数。接入任务后，这里会显示最近有效的上下文占用。');
    return live+`<div class="op-pair">${rows.map(t=>{
      const {context:c,lastReading,transfer:h}=t.monitoring, pref=t.p.contextPolicy;
      const r=validWindow(lastReading)?lastReading:null;
      const source=s?.demo?'演示数据':r?.trigger==='PostToolUse'?'任务回执 · Hook 检查':
        r?.trigger==='stage'?'任务回执 · 阶段检查':'任务回执';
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
        ${gauge(n,threshold,meterTone(t,n,threshold))}
        <small>${r?'采样时':'设置'}阈值 ${fmt(threshold)}%</small>
        ${r?windowStats(r,source):''}
        <dl class="op-facts"><dt>最后有效读数</dt><dd>${r?stamp(r.observed_at||r.at):'无'}</dd>
        <dt>当前项目偏好</dt><dd>${esc(modes[pref.mode])} · ${fmt(pref.at)}%</dd>
        <dt>最近检查</dt><dd>${c?esc(reason[c.reason] || (c.action==='unavailable'?'无法采样':'已检查')):'无'}</dd>
        <dt>剩余交接次数</dt><dd>${fmt(h && (c?.remaining==null || Date.parse(h.at)>=Date.parse(c.at))?h.remaining:c?.remaining)}</dd></dl></div>`,open(t));
    }).join('')}</div><p class="op-foot">按任务回执刷新。达到阈值后仍需满足交接条件、审批和剩余次数要求。</p>`;
  }

  // Each column follows a dependency tier. Resolve only known edges and bound malformed cycles.
  function layout(list,selected,explicit=false) {
    const byId=new Map(list.map(n=>[n.id,n]));
    const roots=explicit?list:list.slice(1), layers=explicit?[]:[[list[0]]];
    const remaining=new Set(roots), counts=new Map(), children=new Map();
    for (const node of roots) {
      const parents=node.depends.map(k=>byId.get(k)).filter(n=>remaining.has(n));
      counts.set(node,parents.length);
      for (const p of parents) {
        if (!children.has(p)) children.set(p,[]);
        children.get(p).push(node);
      }
    }
    let ready=roots.filter(n=>!counts.get(n));
    while (remaining.size) {
      // Multiple rounds on one thread can form a cycle. Keep the recorded back edge.
      if (!ready.length) ready=[remaining.values().next().value];
      layers.push(ready);
      const next=[];
      for (const node of ready) {
        remaining.delete(node);
        for (const child of children.get(node)||[]) {
          const count=counts.get(child)-1;
          counts.set(child,count);
          if (remaining.has(child) && count===0) next.push(child);
        }
      }
      ready=next;
    }
    const rows=(value,cols)=>Math.max(0,Math.ceil(Array.from(value||'').length/cols)-1);
    const compact=typeof window!=='undefined' && window.innerWidth<=400;
    const w=compact?224:266;
    for (const n of list) {
      const extra=rows(n.displayModel,compact?9:14)+rows(n.roleLabel,compact?5:7)+rows(n.mode,compact?8:11);
      n.h=142+20*extra;
    }
    // Give long edges a clear lane above intervening cards and distinct attachment points.
    const edges=[], ports=new Map();
    layers.forEach((col,i)=>col.forEach(n=>{
      n.x=16+(w+54)*i;
      ports.set(n,{incoming:[],outgoing:[]});
    }));
    let lanes=0;
    for (const n of roots) for (const link of n.links || n.depends.map(id=>({id,kind:'dependency'}))) {
      const p=byId.get(link.id);
      if (!p || p===n) continue;
      const edge={p,n,kind:link.kind,lane:n.x-p.x===w+54?0:++lanes};
      ports.get(p).outgoing.push(edge);
      ports.get(n).incoming.push(edge);
      edges.push(edge);
    }
    const top=lanes*12, sizes=layers.map(col=>col.reduce((sum,n)=>sum+n.h+16,0));
    const height=20+top+sizes.reduce((max,size)=>Math.max(max,size),0);
    layers.forEach((col,i)=>{
      let y=(height+top-sizes[i])/2+8;
      for (const n of col) {
        n.y=n===list[0]?Math.min(y,top+34+n.h):y;
        y+=n.h+16;
      }
    });
    function distribute(group,key,peer,h) {
      group.sort((a,b)=>b.lane-a.lane || a[peer].y-b[peer].y);
      const step=Math.min(18,(h-48)/Math.max(1,group.length-1));
      group.forEach((e,i)=>e[key]=(i-(group.length-1)/2)*step-(e.lane?12:0));
    }
    for (const [n,{incoming,outgoing}] of ports) {
      distribute(incoming,'dy','p',n.h);
      distribute(outgoing,'sy','n',n.h);
    }
    // Group direct ownership on one rail. Only recorded dependencies have arrowheads.
    const wires=[], root=list[0], x=root.x+w, y=root.y+root.h/2, rail=x+27;
    const direct=explicit?[]:roots.filter(n=>!n.depends.length);
    if (direct.length) {
      const ends=direct.map(n=>n.y+n.h/2);
      wires.push(`<path class="op-rail" d="M${x} ${y}H${rail} M${rail} ${Math.min(y,...ends)}V${Math.max(y,...ends)}"/>`);
    }
    for (const n of direct) {
      const end=n.y+n.h/2, active=n===selected?' is-selected':'';
      wires.push(`<g class="op-branch${active}"><path d="M${rail} ${end}H${n.x-2}"/><circle cx="${rail}" cy="${end}" r="2.6"/></g>`);
    }
    // A single trunk for sibling delegates. Only explicit, adjacent links may join it.
    // Give concurrent families their own lanes and keep multi-parent links separate.
    const families=new Map();
    for (const [p,{outgoing}] of ports) {
      const children=outgoing.filter(edge=>edge.kind==='delegate' && !edge.lane &&
        ports.get(edge.n).incoming.length===1);
      if (children.length<2) continue;
      if (!families.has(p.x)) families.set(p.x,[]);
      families.get(p.x).push({p,children});
    }
    for (const group of families.values()) group.forEach(({p,children},i)=>{
      const from=p.x+w, start=p.y+p.h/2, trunk=from+12+30*(i+1)/(group.length+1);
      const ends=children.map(({n})=>n.y+n.h/2);
      wires.push(`<path class="op-rail op-tree" d="M${from} ${start}H${trunk} M${trunk} ${Math.min(start,...ends)}V${Math.max(start,...ends)}"/>`);
      for (const edge of children) {
        const n=edge.n, end=n.y+n.h/2, selectedBranch=n===selected?' is-selected':'';
        edge.grouped=true;
        wires.push(`<g class="op-branch${selectedBranch}"><path class="op-delegate${selectedBranch}" d="M${trunk} ${end}H${n.x-4} m-6 -4 6 4 -6 4"/><circle cx="${trunk}" cy="${end}" r="2.6"/></g>`);
      }
    });
    for (const {p,n,lane,sy,dy,kind,grouped} of edges) {
      if (grouped) continue;
      const from=p.x+w, start=p.y+p.h/2+sy, to=n.x-4, end=n.y+n.h/2+dy;
      const segment=lane?`H${from+14}V${top-(lane-1)*12}H${to-14}V${end}H${to}`:
        `C${from+30} ${start} ${to-30} ${end} ${to} ${end}`;
      const selectedEdge=n===selected || (explicit && p===selected);
      const style=`op-${kind}${selectedEdge?' is-selected':''}`;
      wires.push(`<path class="${style}" d="M${from} ${start}${segment} m-6 -4 6 4 -6 4"/>`);
    }
    return {width:layers.length*(w+54)-22,height,w,wires:wires.join('')};
  }
  function modelInfo(n) {
    const value=n.model || n.sessionModel || n.requested;
    const source=n.model?'执行模型':n.sessionModel?'会话模型':!n.requested?'模型':
      n.collaboration==='原生协作'?'登记模型':n.role==='execution'?'预设模型':n.role==='turn'?'请求模型':'登记模型';
    return {source,displayModel:value && Object.hasOwn(models,value)?models[value]:value || ''};
  }
  function topologyNode(n,lead,selected,g) {
    const hint=[n.title,n.thread,n.occurrence].filter(Boolean).join(' · ');
    const caption=n.caption || (n.title===n.roleLabel || n.title==='执行回合' ? short(n.thread) : n.title);
    return `<foreignObject x="${n.x}" y="${n.y}" width="${g.w}" height="${n.h}">
      <button class="op-node" data-op-node="${esc(n.id)}" aria-pressed="${selected}" title="${esc(hint)}">
        <span class="node-heading"><b><i aria-hidden="true">${glyph(lead?'agents':'person',16)}</i>${esc(n.roleLabel)}</b>${pill(n.status)}</span>
        <span class="node-name">${n.occurrence?`<small>${esc(n.occurrence)}</small>`:''}${esc(caption)}</span>
        <span class="node-field"><span>协作类型</span><strong>${esc(n.mode)}</strong></span>
        ${n.displayModel?`<span class="node-field"><span>${n.source}</span><strong class="node-model">${esc(n.displayModel)}</strong></span>`:
          `<span class="node-field"><span>对话标识</span><strong class="node-thread">${esc(n.compactThread || short(n.thread))}</strong></span>`}
      </button></foreignObject>`;
  }
  // In a project, follow current work until the user explicitly pins a task.
  // Keep the cross-project monitor's selection independent.
  let topology='', perspective='threads', locate=false;
  function ranked(rows) {
    const rank=t=>active(t) || t.agents.some(active) ? 2 :
      ['registered','queued','starting','handoff','approval'].includes(t.status) ? 1 : closed(t) ? -1 : 0;
    return [...rows].sort((a,b)=>rank(b)-rank(a) || (Date.parse(b.updated)||0)-(Date.parse(a.updated)||0));
  }
  // Session identity belongs to one project. Never infer an owner from a task id.
  const liveStates={active:'跟随中',stopped:'已停止',archived:'已归档',transferred:'已交接'};
  const following=t=>t && (!t.state || t.state==='active');
  const liveState=t=>liveStates[t.state || 'active'] || '历史';
  const liveId=id=>id?.length>15 && !id.startsWith('/') ? id.slice(0,6)+'…'+id.slice(-6) : short(id);
  function sessions(p) {
    if (!p || p.linked || p.unavailable) return [];
    return p.nativeSessions || (p.nativeLive?[p.nativeLive]:[]);
  }
  function selectedLive(s,p) {
    const list=sessions(p);
    const owner=s.teamTask===true && s.teamOwner;
    if (owner) return list.find(t=>t.owner===owner);
    return list.find(t=>t.owner===p.nativeLive?.owner) || list.find(following) || list[0];
  }
  function ownerPicker(p,t) {
    if (!p.nativeSessions?.length || !sessions(p).length) return '';
    const choices=sessions(p).map(item=>[item.owner,liveState(item)+' · '+liveId(item.owner)+
      (item.updated?' · '+stamp(item.updated):'')]);
    if (!t) choices.unshift(['','指定对话暂不可用']);
    const active=sessions(p).filter(following).length;
    const count=p.nativeSessions.length;
    return select('teamOwner','主控对话',choices,t?.owner || '')+
      (count>1?'<small>跟随中 '+active+' · 历史 '+(count-active)+'</small>':'');
  }
  function team(s) {
    const p=choice(s);
    const rows=ranked((p?.ops || []).map(t=>({...t,p})));
    // Live host metadata stays out of task lists, acceptance and workload totals.
    const live=selectedLive(s,p);
    if (live) {
      const row={...live,p,canStop:canStopLive(s,p,live)};
      // Only running sessions take precedence over current tasks in auto mode.
      if (following(live) || !rows.length || s.teamTask===true) rows.unshift(row);
      else rows.push(row);
    } else if (s.teamTask===true) {
      topology='';
      const picker=select('teamTask','协作任务',[
        ['','自动跟随'],[' ','原生实况 · 暂不可用'],...rows.map(r=>[r.id,r.title])
      ],' ');
      return '<div class="op-options">'+picker+ownerPicker(p,null)+'</div>'+
        empty(s.teamOwner?'此项目中未找到指定的主控对话。请重新选择。':'原生实况未启用或授权已结束。可在上方选择已登记任务。');
    }
    return agents({rows,scoped:true,pinned:s.teamTask});
  }
  function checkProgress(t) {
    const a=t.acceptance, messages=[...new Set((t.alerts || []).map(x=>x.title))];
    if (a?.needsCheck) messages.push('已派发分工，尚未登记必需的独立检查职责');
    if (a?.unresolved?.length) messages.push('退回后尚未验收修复的分工 · '+a.unresolved.join('、'));
    const blocked=messages.length ? '<p class="op-block">待处理 · '+esc(messages.join('、'))+'</p>' : '';
    if (!a) return blocked;
    const total=a.required, done=total-a.missing.length;
    const stage=t.status==='cancelled'?'任务已取消':a.limited?'验收受限':a.needsCheck?'待补独立检查':
      a.unresolved?.length?'待修复退回分工':a.pending?'待回收':
      a.ready?'待主控结案':'待补分工或检查';
    const note=t.status==='completed'?'已结案':stage;
    const upstream=a.waiting.length?'先回收并固定版本 · '+a.waiting.join('、'):'';
    return '<div class="op-checks"><div class="op-row"><b>'+esc(note)+'</b><small>'+
      (total?'必需职责 '+done+' / '+total:a.needsCheck?'尚缺检查职责':'主控核验')+' · 退回 '+a.retries+' 次</small></div>'+
      (total?gauge(100*done/total,100,'mint'):'')+
      (a.labels?.length?'<div class="op-responsibilities">'+a.labels.map(name=>
        '<span>'+esc(name)+' · '+(a.missing.includes(name)?'待核实':'已登记')+'</span>').join('')+'</div>':
        a.missing.length?'<p>待核实 · '+esc(a.missing.join('、'))+'</p>':'')+
      (upstream?'<p>'+esc(upstream)+'</p>':'')+blocked+'</div>';
  }
  const viewNames={threads:'对话关系',assignments:'分工依赖',events:'执行时间线'};
  const relations={origin:'来源',handoff:'交接',delegate:'委派',dependency:'前置',retry:'返工 / 复验'};
  const isTurn=n=>n.role==='turn' && n.collaboration!=='原生协作';
  const keyOf=n=>n.nodeKey || n.id;
  const roundButton=(n,text)=>`<button class="op-link" data-op-round="${esc(keyOf(n))}">${esc(text)}${glyph('next',14)}</button>`;
  function eventLog(records,items,live) {
    const rows=records.map(event=>{
      const n=items.get(event.nodeKey);
      const text=[event.roleLabel,event.title].filter(Boolean);
      const when=live && Number.isFinite(Date.parse(event.at))
        ?new Date(event.at).toLocaleString('zh-CN',{hour12:false}):stamp(event.at);
      return `<li><div class="op-row"><strong>${esc(event.kind)}</strong><time>${esc(when)}</time></div>
        <div>${esc([...new Set(text)].join(' · '))}</div>
        <div class="op-row"><code>${esc(event.thread || '未登记')}</code>${event.status?pill(event.status):''}
        ${n?roundButton(n,'查看分工'):''}</div></li>`;
    });
    return (live?'':'<p class="op-legend">按登记顺序排列，登记间隔不能代表实际耗时。</p>')+
      (rows.length?'<ol class="op-log">'+rows.join('')+'</ol>':empty('暂无可核实的执行事件。'));
  }
  function relationshipNodes(t,threads,items) {
    const raw=threads?t.relations.nodes:[...items.values()];
    const nodes=raw.map(n=>{
      const links=threads?(n.parents||[]).filter(p=>['origin','handoff','delegate'].includes(p.kind)):
        [...(n.edges||[]).map(id=>({id,kind:'dependency'})), ...(n.retryOf?[{id:n.retryOf,kind:'retry'}]:[])];
      const rounds=threads?(n.rounds||[]).map(key=>items.get(key)).filter(Boolean):[];
      const unknown=threads && n.kind==='agent' && !links.length;
      const leadName=t.live?(following(t)?'当前主控':'历史主控'):t.owner?'任务主控':'主控待核实';
      const label=threads && n.kind==='lead'?leadName:t.live && n.kind==='previous'?'前任主控':n.roleLabel;
      const previous=t.live && n.kind==='previous';
      return {...n,registration:n.id,id:threads?n.id:keyOf(n),links,depends:links.map(p=>p.id),rounds,
        title:previous?label:n.title,status:previous?'transferred':n.status,
        roleLabel:label||'执行',occurrence:rounds.length>1?rounds.length+' 轮':'',
        compactThread:t.live?liveId(n.thread):null,
        caption:unknown?'上级未知 · '+(n.title || short(n.thread)):t.live?n.path:null,
        mode:t.live?'宿主原生':[n.collaboration,t.profileLabel].filter(Boolean).join(' · ') || '原生协作',
        ...modelInfo(n)};
    });
    if (!threads) {
      const same=new Map();
      for (const n of nodes) if (n.thread) {
        const key=n.dialogueKey || n.thread;
        if (!same.has(key)) same.set(key,[]);
        same.get(key).push(n);
      }
      for (const group of same.values()) if (group.length>1)
        group.forEach((n,i)=>n.occurrence=`第 ${i+1} / ${group.length} 轮`);
    }
    return nodes;
  }
  const methods={direct:'主控直接完成',reuse:'同职责复用',parallel:'并行执行',independent:'独立检查'};
  const number=n=>Number.isFinite(n)?n.toLocaleString('zh-CN'):'未知';
  const timing=n=>Number.isFinite(n)?(n/1000).toFixed(2)+' 秒':'未知';
  function insights(t,scoped) {
    const a=t.analysis, advice=t.p.collaborationAdvice;
    const issues=(t.refusals||[]).map(x=>`<p class="op-block">未派发 · ${esc(x)}</p>`).join('');
    if (a?.shared) return issues+'<small>同一主控登记多项任务，无法分摊用量，本组不参与比较。</small>';
    if (!a?.eligible && !a?.measured) return issues;
    const disabled=!scoped || t.p.linked || state.readonly || state.demo || !state.canControl;
    const lookup=!disabled && a?.eligible && ['completed','cancelled'].includes(t.status)
      && !a.complete ? `<button class="op-link" data-op-measure="${esc(t.id)}">核对本任务用量</button>`:'';
    const measured=a.complete ? `<div class="op-row"><b>主控 ${number(a.leadTurns)} 回合 · ${(100*a.lead/a.total).toFixed(1)}% 用量</b>
      <span>全组 ${number(a.total)} Token · 扣除缓存 ${number(a.uncached)}</span></div>
      <p>首轮至末轮 ${number(a.seconds)} 秒 · 子回合重叠 ${timing(a.overlap)} · 间隔 ${timing(a.gap)} · 返工 ${number(a.retryCost)} Token</p>
      ${a.slowest?'<p>最长子回合　'+roundButton(t.agents.find(n=>n.id===a.slowest),a.slowest)+'</p>':''}
      ${a.chain.length?'<p>实测耗时最长的依赖链　'+a.chain.map(k=>roundButton(t.agents.find(n=>n.id===k),k)).join(' → ')+'</p>':''}
      <small>重叠时段只计一次，可能包含上级等待。间隔不代表空闲。${a.chain.length?'仅计算有前置或返工证据的链路。':'缺少依赖链证据。'}</small>`:
      `<small>${a.measured?'已核实 '+number(a.measured)+' 个回合，整体缺测':'暂无完整计量'}。间隔、主控占比和返工用量未知。</small>`;
    const ev=advice?.evidence;
    const compare=advice?.recommendation && ev?.condition===a.condition
      ? `<details><summary>同条件建议 · ${methods[advice.recommendation]} · ${advice.samples} 项</summary>
        <p>${esc(advice.reason)}</p>${ev.rows.map(r=>`<p>${methods[r.mode]} · 一次通过 ${r.firstPass}/${r.count} · 失败 ${r.failed} · 返工 ${r.retries}
         · 共 ${number(r.seconds)} 秒 · 主控 / 全组 / 非缓存 ${number(r.lead)} / ${number(r.total)} / ${number(r.uncached)} Token
         <br><small>${esc(r.ids.join('、'))}</small></p>`).join('')}</details>`
      : '<small>'+esc(advice && !advice.recommendation?advice.reason:'当前条件没有足够可比记录。')+'</small>';
    return issues+`<section class="op-analysis"><div class="op-row"><b>协作耗时与用量</b>${lookup}</div>${measured}${compare}</section>`;
  }
  function dispatchInfo(a,field) {
    const d=a.dispatch, u=a.measurement, c=u?.tokens;
    const pair=x=>[x?.model||'继承',x?.reasoning_effort||'继承'].join(' / ');
    return (d?field(d.scope==='project'?'项目偏好':'全局偏好',pair(d.preference))+
      field('派发请求',d.reuse?'复用原会话':pair(d.spawn))+
      field('上下文',({none:'独立',all:'完整继承',reuse:'复用'})[d.fork_turns]||'未知')+
      field('会话记录',[a.sessionModel||'未知',a.sessionEffort||'未知'].join(' / '))+
      field('执行实报',[a.model||'未知',a.actualEffort||'未知'].join(' / ')):'')+
      (c?field('宿主回合',u.turn)+field('回合耗时',timing(u.end-u.start))+
        field('输入 / 缓存 / 新输入',[c.inputTokens,c.cachedInputTokens,c.inputTokens-c.cachedInputTokens].map(number).join(' / '))+
        field('输出 / 其中推理',[c.outputTokens,c.reasoningOutputTokens].map(number).join(' / '))+field('总 Token',number(c.totalTokens)):'');
  }
  function checkUsage(p,t) {
    modal('核对本任务用量',`<p>${esc(p.name)} · ${esc(t.title)}</p><p>仅核对此任务主控和已登记下级的宿主回合、时间、模型与计量元数据，保存在本机记录中。缺少完整归属时不计算整体用量。</p>
      <div class="actions"><button id="measureNow" class="primary">允许本次核对</button></div>`);
    $('measureNow').onclick=()=>act(async()=>{
      const v=await request('native-usage',{project:p.id,task:t.id,owner:t.owner,confirm:true});
      $('modal').close();
      await refresh(p.id,t.id,false,'run',false,{runTab:'team'});
      notify(v.complete?'已核对本任务计量':'部分回合无法归属，未汇总');
    });
  }
  function recovery(p,t,assignment) {
    const key={project:p.id,task:t.id,assignment};
    const labels={available:'可回收',archived:'已归档',scheduled:'已预约',blocked:'保留原状',cancelled:'已取消',unknown:'待核实',requested:'已请求'};
    const actions={archive:'确认归档整棵子树',restore:'确认恢复整棵子树',schedule:'确认延迟归档',cancel:'取消预约'};
    const show=v=>{
      const choices=!v.revision ? [] : v.state==='available'?['archive','schedule']:v.state==='scheduled'?['cancel']:v.state==='archived'?['restore']:[];
      modal('子对话回收 · '+(labels[v.state]||'待核实'),`<p>${esc(p.name)} · ${esc(t.title)} · ${esc(assignment)}</p>
        ${v.thread?`<code>${esc(v.thread)}</code><p>含全部下级，共 ${number(v.count)} 个对话。</p>`:''}
        <p>${esc(v.reason)} ${v.due?esc(stamp(v.due)):''}</p>
        ${choices.includes('schedule')?'<label class="field">延迟分钟数（1–1440）<input type="number" id="archiveDelay" min="1" max="1440" value="30"></label><p class="muted">仅本次服务运行期间有效，到时重新核对。可提前取消。</p>':''}
        <div class="actions">${choices.map(k=>`<button data-recovery="${k}">${actions[k]}</button>`).join('')}</div>
        ${(v.history||[]).map(h=>`<p><small>${esc(stamp(h.at))} · ${esc(actions[h.action]||'回收')} · ${esc(labels[h.state]||'待核实')}</small></p>`).join('')}`);
      for(const b of $('content').querySelectorAll('[data-recovery]')) b.onclick=()=>act(async()=>{
        const action=b.dataset.recovery;
        show(await request('native-recovery',{...key,action,revision:v.revision,confirm:true,
          ...(action==='schedule'?{minutes:$('archiveDelay').valueAsNumber}:{})}));
      });
    };
    act(async()=>show(await request('native-recovery',{...key,action:'inspect'})));
  }

  function nodeDetail(n,list,items,threads,t) {
    const live=t.live, a=threads?n.rounds.at(-1):items.get(n.id);
    const canRecover=!live && t.analysis?.eligible && a?.status==='accepted' && t.status==='completed' && !t.p.linked &&
      section==='run' && state.canControl && !state.demo && !state.readonly;
    const index=new Map(list.map(a=>[a.id,a]));
    const field=(k,v)=>`<dt>${k}</dt><dd>${esc(v)}</dd>`;
    const describe=a=>a?[a.roleLabel,a.title,a.compactThread || short(a.thread)].filter(Boolean).join(' · ')+'（'+
      (statuses[a.status]||statusText[a.status]||'待核对')+'）':'未找到对应登记';
    const links=n.links.map(p=>field(relations[p.kind],describe(index.get(p.id)))).join('');
    const children=list.flatMap(child=>child.links.filter(p=>p.id===n.id).map(p=>
      field(({delegate:'委派给',handoff:'交接给',origin:'发起任务',dependency:'后续分工',retry:'后续复验'})[p.kind],describe(child)))).join('');
    const from=n.parentKey?describe(items.get(n.parentKey)):n.dispatcher?'任务主控 · '+n.dispatcher:'未知';
    const rounds=n.rounds.map((a,i)=>`<li><div class="op-row">${roundButton(a,'第 '+(i+1)+' 轮 · '+a.roleLabel)}
      ${pill(a.status)}</div><div>${esc(a.title)}</div><small>${stamp(a.started)} · ${esc(a.id)}</small></li>`).join('');
    return `<div class="op-content"><div class="op-row"><b>${esc([...new Set([n.roleLabel,n.title].filter(Boolean))].join(' · '))}</b>${pill(n.status)}</div>
      <dl class="op-facts">${field('对话标识',n.thread || '未登记')}
      ${live && n.path?field('Agent 路径',n.path):''}
      ${n.displayModel?field(n.source,n.displayModel):''}
      ${threads ? links || (n.kind==='agent'?field('上级对话',live?'宿主未提供':'未知，缺少委派登记'):''):
        field('分工编号',n.registration)+field('派发方',from)+links+
        (!n.edges?.length?field('前置分工',n.inferred?'未登记':'无'):'')}
      ${!threads && a?dispatchInfo(a,field):''}
      ${children}${field('最近进展',stamp(n.updated))}</dl>
      ${canRecover?`<button class="op-link" data-op-recovery="${esc(a.id)}" data-task-id="${esc(t.id)}">核对子对话回收</button>`:''}
      ${rounds?'<ol class="op-rounds" aria-label="分工轮次">'+rounds+'</ol>':''}</div>`;
  }
  function nativeGraph(t) {
    const items=new Map(t.agents.filter(n=>!isTurn(n)).map(n=>[keyOf(n),n]));
    if (t.live && perspective==='assignments') perspective='threads';
    const threads=perspective==='threads';
    const tabs=Object.entries(viewNames).filter(([id])=>!t.live || id!=='assignments').map(([id,title])=>
      `<button data-op-view="${id}" aria-pressed="${perspective===id}">${title}</button>`).join('');
    const current=t.relations.nodes.find(n=>n.kind==='lead' && n.thread && n.thread===t.owner);
    const link=current && !t.p.linked && typeof threadLink==='function'?threadLink(current.thread,t.live?'打开主控对话':'打开任务主控'):'';
    const locateButton=current?`<button class="op-link" data-op-lead="${esc(current.id)}">${glyph('agents',16)}定位主控</button>`:'';
    const switcher=`<div class="op-row op-views"><nav class="op-tabs" aria-label="协作视图">${tabs}</nav>
      <div class="op-row">${locateButton}${link}</div></div>`;
    if (perspective==='events') return switcher+eventLog(t.relations.events||[],items,t.live);
    const list=relationshipNodes(t,threads,items);
    if (!list.length) return switcher+empty(t.live?'暂未取得原生对话关系。':threads?'暂无对话登记。':'尚未登记分工。');
    const chosen=list.find(n=>n.id===filters.node) || (threads && list.find(n=>n.kind==='lead')) || list[0];
    filters.node=chosen.id;
    const graph=layout(list,chosen,true);
    const types=new Set(list.flatMap(n=>n.links.map(l=>l.kind)));
    const legend=[...types].map(kind=>`<span class="op-${kind}">${relations[kind]}</span>`).join('');
    const unknown=threads && list.some(n=>n.kind==='agent' && !n.links.length);
    const hint=t.live?(types.has('handoff')?'虚线表示已确认的主控交接。':!following(t)?'保留最后一次采集的对话关系。':unknown?'上级未知的对话保持独立。':list.length===1?'等待主控派发新的 Agent。':'箭头指向直属下级。'):
      threads?(unknown?'上级未知的对话保持独立。':'同一对话的多轮分工合并显示。'):
      '每轮分工单列。'+(types.size?'箭头从前置分工或退回轮次指向后续分工。':'未记录分工间的依赖或返工关系。');
    return switcher+`<div class="op-legend op-types">${legend}${hint}</div>
      <div class="op-canvas" tabindex="0" data-view="${perspective}" aria-label="${viewNames[perspective]}，选择节点查看详情">
      <svg width="${graph.width}" height="${graph.height}" xmlns="http://www.w3.org/2000/svg">
      <g class="op-wires" fill="none" stroke-width="1.6" aria-hidden="true">${graph.wires}</g>
      ${list.map(n=>topologyNode(n,n.kind==='lead',n===chosen,graph)).join('')}</svg></div>`+
      nodeDetail(chosen,list,items,threads,t);
  }
  function canStopLive(s,p,t) {
    return !!(s.canControl && !s.readonly && !s.demo && !p?.linked && following(t) &&
      t.owner && t.session && (!s.teamTask || s.teamTask===true));
  }
  function stopLive(s) {
    const p=choice(s), live=selectedLive(s,p);
    if (!canStopLive(s,p,live)) return;
    const {owner,session}=live;
    act(async()=>{
      await request('native-live',{action:'stop',project:p.id,owner,session});
      if (state.project===p.id && section==='run' && state.runTab==='team' &&
          (!state.teamTask || state.teamTask===true) && selectedLive(state,choice(state))?.owner===owner)
        await refresh(p.id,p.nativeSessions?true:null,true,'run',false,{runTab:'team',teamOwner:owner});
      notify('已停止此对话采集，后续调用 Skill 不会自动恢复');
    });
  }
  function liveContext(t,details=false) {
    const c=t.context;
    if (!c) return '';
    const historical=!following(t);
    const measured=['ok','warn','critical'].includes(c.action) && Number.isFinite(c.percent) && validWindow(c);
    const notice=!historical && measured && ['warn','critical'].includes(c.action);
    const tone=historical || !measured?'gray':notice?c.action==='critical'?'rose':'gold':'mint';
    const value=measured?c.percent.toFixed(1)+'%':c.action==='off'?'已关闭':'暂无读数';
    const message=historical?'历史读数，已停止更新':c.action==='off'?'已按项目偏好关闭':
      c.message || (!measured?'等待宿主读数':notice?'请考虑更换主控':'仅提醒，不自动交接');
    const adaptive=c.policy==='adaptive', w=c.workload;
    const threshold=[adaptive?'动态提醒':c.policy==='fixed'?'固定提醒':'提醒阈值',
      Number.isFinite(c.threshold) && c.threshold+'%',
      !historical && Number.isFinite(c.criticalThreshold) && '· 建议更换主控 '+c.criticalThreshold+'%'].filter(Boolean).join(' ');
    const facts=[];
    if (measured && !historical && adaptive) {
      facts.push(Number.isFinite(c.growthPerMinute)
        ? '近期增长 '+fmt(Math.round(c.growthPerMinute))+' Token/分钟':'增长速度待采样');
      if (w?.tasks>0) facts.push('未结任务 '+fmt(w.tasks)+'（可收尾 '+fmt(w.ready)+'）',
        '未完成职责 '+fmt(w.remaining),'待回收分工 '+fmt(w.pending));
      else facts.push(w?.tasks===0?'无在册未结任务':'任务状态未知');
      if (Number.isSafeInteger(c.activeAgents)) facts.push('未结束的下级 '+fmt(c.activeAgents));
    }
    if (details && measured && c.at) facts.push('采样于 '+stamp(c.at));
    const extra=facts.length?'<small>'+esc(facts.filter(Boolean).join(' · '))+'</small>':'';
    return `<div class="op-live-context ${tone}"${notice?' role="status"':''}>
      <div class="op-row"><strong>${glyph('meter',16)}主控上下文 ${value}</strong>
      ${measured?gauge(c.percent,c.threshold,tone)+`<span>${threshold}</span>`:''}
      <span>${esc(message)}</span></div>
      ${measured?windowStats(c,'Codex 自动识别'):''}${extra}</div>`;
  }
  function sessionMeter(p) {
    const list=sessions(p).filter(t=>t.context);
    if (!list.length) return '';
    return '<div class="op-pair">'+list.map(t=>box('主控 · '+esc(liveId(t.owner)),
      '<div class="op-row"><small>'+esc(liveState(t))+'</small><code>'+esc(t.owner)+'</code></div>'+
      liveContext(t,true),`<button class="op-link" data-op-owner="${esc(t.owner)}">查看协作${glyph('next',14)}</button>`,
      'op-session')).join('')+'</div>';
  }
  function liveSummary(nodes) {
    const children=new Map(), agents=nodes.filter(n=>n.kind==='agent');
    const queue=nodes.filter(n=>['lead','previous'].includes(n.kind)).map(n=>[n.id,1]);
    for (const node of agents) for (const p of node.parents || []) if (p.kind==='delegate') {
      if (!children.has(p.id)) children.set(p.id,[]);
      children.get(p.id).push(node.id);
    }
    // Each confirmed lead starts a new tree. Handoffs do not increase delegation depth.
    const visited=new Set();
    let depth=0;
    for (const [id,level] of queue) {
      if (visited.has(id)) continue;
      visited.add(id);
      depth=Math.max(depth,level);
      for (const child of children.get(id) || []) queue.push([child,level+1]);
    }
    const count=status=>agents.filter(n=>n.status===status).length;
    return [agents.length+' 个下级 Agent',depth?depth+' 层（含主控）':'', '执行中 '+count('executing'),
      '已发现 '+count('observed'),'回合结束 '+count('finished'),
      ...['interrupted','failed','closed'].filter(count).map(k=>statuses[k]+' '+count(k))].filter(Boolean).join(' · ');
  }
  function handoffLinks(t) {
    const linked=(from,to)=>to.relations.nodes.some(n=>n.kind==='lead' && n.thread===to.owner &&
      n.parents?.some(p=>p.id===from.owner && p.kind==='handoff'));
    return sessions(t.p).map(other=>{
      if (other.owner===t.owner) return '';
      const label=linked(other,t)?'查看上任主控':linked(t,other)?'查看接任主控':'';
      return label?`<button class="op-link" data-op-owner="${esc(other.owner)}">${label} · ${esc(liveId(other.owner))}${glyph('next',14)}</button>`:'';
    }).join('');
  }
  function livePanel(t) {
    const nodes=t.relations.nodes;
    const warnings=[t.issue,t.truncated?'已达到显示上限，部分原生记录未显示。':''].filter(Boolean);
    const notice=warnings.length?`<div class="op-note" role="status">${esc(warnings.join(' '))}</div>`:'';
    const cadence=t.cursor && t.interval>1?' · 等待新委派':
      [1,3,10,30].includes(t.interval)?' · '+t.interval+' 秒刷新':'';
    const timing=!following(t)?liveState(t)+(t.updated?' · 最后更新 '+esc(stamp(t.updated)):''):
      t.expires?'授权至 '+esc(stamp(t.expires)):'持续跟随'+cadence;
    const message=t.state==='stopped'?'已停止自动采集。可在原对话中要求 Continuum 恢复采集。':
      !following(t)?'历史快照 · 状态截至停止采集时':'Codex 宿主 · 仅显示授权后新建的下级';
    const meta=`<div class="op-row op-live-meta">
      <span>${glyph('pulse',16)}${message}</span>
      <div class="op-row"><small>${timing}</small>
      ${t.canStop?'<button class="op-link" data-op-stop-live title="停止后需在原对话中明确恢复采集，Agent 继续执行">停止采集</button>':''}</div></div>`;
    return box(following(t)?'原生实况':'原生协作历史',meta+handoffLinks(t)+liveContext(t)+notice+nativeGraph(t),
      '<small>'+liveSummary(nodes)+'</small>','op-live')+
      '<p class="op-foot">“已发现”表示宿主已记录委派关系。执行状态以宿主提供的事件为准，验收结果请查看相应任务。</p>';
  }
  function agents({rows,scoped,pinned}) {
    if (!rows.length) {
      topology='';
      return empty(scoped?'本项目暂无任务。开始协作后，分工和状态会自动显示在这里。':'暂无可查看的任务。');
    }
    // Boolean true is the live channel. Task IDs are non-empty trimmed strings.
    const t=scoped ? rows.find(r=>(r.live?true:r.id)===pinned) || rows[0] :
      rows.find(r=>key(r)===filters.task) || rows.find(r=>r.agents.length) || rows[0];
    if (!scoped) filters.task=key(t);
    const identity=JSON.stringify([!!scoped,t.p.id,t.id,t.live?t.owner:null]);
    if (topology!==identity) {
      filters.node='';
      perspective='threads';
    }
    topology=identity;
    const channel=r=>r.live && !following(r)?'原生协作历史':r.title;
    const picker=scoped ? select('teamTask','协作任务',[
      ['','自动跟随 · '+channel(rows[0])],
      ...rows.map(r=>[r.live?' ':r.id,r.live?channel(r):(statuses[r.status] || statusText[r.status] || '任务')+' · '+r.title])
    ],pinned===true?' ':pinned || '') : select('task','协作任务',rows.map(r=>[key(r),r.p.name+' · '+r.title]));
    const liveLink=scoped && !t.live && rows[0].live
      ?`<button class="op-link" data-op-live>${glyph('pulse',16)}查看原生实况</button>`:'';
    const header=`<div class="op-options">${picker}${liveLink}${t.live?ownerPicker(t.p,t):open(t)}</div>`;
    if (t.live) return header+livePanel(t);
    if (t.relations) {
      const nodes=t.relations.nodes, entries=t.agents.filter(n=>!isTurn(n));
      const count=nodes.filter(n=>n.thread).length;
      const note=nodes.some(n=>n.model)?'执行模型来自宿主回执。':'本任务没有执行模型回执。';
      return header+box('协作拓扑',checkProgress(t)+insights(t,scoped)+nativeGraph(t),
        `<small>${count} 个对话标识 · ${entries.length} 个分工</small>`)+
        '<p class="op-foot">'+note+'角色、派发和裁决来自登记。会话模型与登记模型仅供参考。</p>';
    }
    const lead = {id:'',roleLabel:'主控',title:t.title,thread:t.owner,status:t.status,depends:[],
      model:t.ownerModel,sessionModel:t.ownerSessionModel,collaboration:t.collaboration,started:t.started,updated:t.updated};
    const list=[lead,...t.agents.map(a=>({...a,id:a.nodeKey||a.id,depends:a.edges||a.depends}))];
    for (const n of list) {
      Object.assign(n,modelInfo(n));
      n.mode=[n.collaboration,t.profileLabel].filter(Boolean).join(' · ') || '任务协作';
      n.roleLabel ||= n.role==='turn'?'独立执行':'执行';
    }
    // A reused identifier may have several separately reviewed assignments.
    const threads=new Map();
    for (const n of list.slice(1)) {
      if (isTurn(n) || !n.thread) continue;
      if (!threads.has(n.thread)) threads.set(n.thread,[]);
      threads.get(n.thread).push(n);
    }
    for (const group of threads.values()) if (group.length>1) {
      group.forEach((n,i)=>n.occurrence=`同标识 ${i+1}/${group.length}`);
    }
    const chosen=list.find(n=>n.id===filters.node) || lead;
    filters.node=chosen.id;
    const graph=layout(list,chosen);
    const notes=[];
    if (t.agents.length) notes.push('主控连线表示分工归属'+(t.agents.some(a=>a.depends.length)?'，箭头表示前置依赖。':'，未记录分工间的依赖。'));
    if (!list.some(n=>n.model)) notes.push('本任务没有执行模型回执。');
    const diagram=`<div class="op-canvas" tabindex="0" aria-label="主控及任务依赖图，选择节点查看详情">
      <svg width="${graph.width}" height="${graph.height}" xmlns="http://www.w3.org/2000/svg">
      <g class="op-wires" fill="none" stroke-width="1.6" aria-hidden="true">${graph.wires}</g>
      ${list.map(n=>topologyNode(n,n===lead,n===chosen,graph)).join('')}</svg></div>`;
    const deps=chosen.depends.map(id=>{
      const n=list.find(node=>node.id===id);
      return n ? n.title+'（'+(statuses[n.status]||'待核对')+'）' : '未识别的分工';
    });
    const detail=`<div class="op-content"><div class="op-row"><b>${esc([...new Set([chosen.roleLabel,chosen.title])].join(' · '))}</b>${pill(chosen.status)}</div>
      <dl class="op-facts"><dt>对话标识</dt><dd>${esc(chosen.thread || '未登记')}${chosen.occurrence?' · '+chosen.occurrence:''}</dd>
      <dt>${chosen.source}</dt><dd>${esc(chosen.displayModel || '未记录')}${chosen.requested && chosen.model && chosen.requested!==chosen.model?'（请求 '+esc(chosen.requested)+'）':''}</dd>
      <dt>前置分工</dt><dd>${esc(deps.join('、') || (chosen.inferred?'未登记':'无'))}</dd>
      <dt>最近进展</dt><dd>${stamp(chosen.updated)}</dd></dl></div>`;
    const turns=t.agents.filter(isTurn).length;
    const counts=[`${t.agents.length-turns} 个分工`,threads.size?`${threads.size} 个分工对话标识`:'',
      turns?`${turns} 个独立执行线程`:''].filter(Boolean).join(' · ');
    return header+
      box('协作拓扑',checkProgress(t)+(notes.length?`<p class="op-legend">${notes.join(' ')}</p>`:'')+diagram+detail,`<small>${scoped?'活跃 '+t.agents.filter(active).length+' · ':''}${counts}</small>`)+
      '<p class="op-foot">主控状态随任务更新。执行模型来自宿主回执，会话模型来自已核对的会话信息。登记、预设与请求模型仅供参考。</p>';
  }
  function timeline({transfers}) {
    return box('主控变更',transfers.map(x=>event(x)).join('') || empty('尚无交接记录。'),
      `<small>共 ${transfers.length} 条 · 最新在前</small>`);
  }
  const runTabs={team:'Agent 协作',watch:'无人值守',meter:'上下文',timeline:'交接时间线'};
  function projectPage(s,section) {
    const p=choice(s);
    if (!p || s.linkError || !p.ops) return '';
    const data=s.runTab==='team' && section==='run'?null:snapshot(s,true);
    if (section==='overview') return projectSummary(data,p);
    const tab=s.runTab, tabs=Object.entries(runTabs).map(([id,label])=>
      `<button data-op-tab="${id}" aria-pressed="${id===tab}">${glyph(id==='team'?'agents':id,16)}${label}</button>`).join('');
    return `<div class="op-options op-monitor"><nav class="op-tabs" aria-label="项目运行监控">${tabs}</nav>
      ${tab==='meter'?jump('settings','协作设置'):''}</div>`+
      (tab==='team'?team(s):tab==='timeline'?timeline(data):tab==='meter'?meter(data,p):watch(data,p));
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
        <span><small>${m.source}</small>${esc(m.displayModel || '未记录')}</span>${pill(n.status)}</div>`;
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
  function alerts({alerts}) {
    const filtered=alerts.filter(a=>(!filters.kind || a.kind===filters.kind) && (!filters.severity || a.level===filters.severity));
    const options=`<div class="op-options">${select('kind','异常类型',[['','全部类型'],...Object.entries(kinds)])}
      ${select('severity','严重程度',[['','全部级别'],['warn','提醒'],['error','错误']])}
      ${select('idle','停滞提醒时长',['15','30','60','120','240'].map(n=>[n,'无更新 ≥ '+n+' 分钟']))}</div>`;
    return options+box('需要核对',filtered.map(a=>issue(a)).join('') || empty('当前筛选下没有告警'),
      `<small>${filtered.length} 条 · 错误优先</small>`)+'<p class="op-foot">长时间没有新记录可能是正常等待。停滞提醒仅供排查，不会自动中断任务。</p>';
  }

  function render(section,s) {
    const enabled=has(section), scoped=['overview','run'].includes(section);
    $('demoBadge').hidden=!s.demo;
    $('opsToolbar').hidden=!enabled;
    $('opsRoom').hidden=!enabled && !scoped;
    if (enabled && !s.projects.some(p=>p.id===filters.project)) filters.project='';
    const data=enabled?snapshot(s):null;
    update('opsNav',Object.entries(names).filter(([id])=>['monitor','alerts'].includes(id)).map(([id,label])=>`<button data-page="${id}" aria-current="${id===section || (id==='monitor' && ['meter','agents','watch','timeline'].includes(section))}">
      ${glyph(id)}${label}${id==='alerts' && data?.alerts.length?'<em>'+data.alerts.length+'</em>':''}</button>`).join(''));
    if (section!=='agents' && !(section==='run' && s.runTab==='team')) topology='';
    if (!enabled && !scoped) return;
    update('opsToolbar',scoped?'':select('project','监控项目',[['','全部项目'],...s.projects.map(p=>[p.id,p.name])]));
    const room=$('opsRoom'), previous=room.dataset.page, focus=document.activeElement;
    const restore=previous===section && room.contains(focus)?focus:null;
    const canvas=room.querySelector('.op-canvas'), prevKey=topology;
    const x=canvas?.scrollLeft, y=canvas?.scrollTop;
    const html=scoped ? projectPage(s,section) : ({monitor:dashboard,meter,agents,timeline,watch,alerts})[section](data);
    update('opsRoom',html);
    room.dataset.page=section;
    if (previous!==section) {
      const current=$('opsNav').querySelector('[aria-current=true]');
      if (current && compactRail.matches) $('opsNav').scrollLeft=current.offsetLeft-$('opsNav').offsetLeft;
    }
    const next=room.querySelector('.op-canvas');
    if (next && room.querySelector('[data-op-view]') && (locate || prevKey!==topology || canvas?.dataset.view!==next.dataset.view)) {
      const chosen=next.querySelector('.op-node[aria-pressed=true]');
      if (chosen) {
        const area=next.getBoundingClientRect(), node=chosen.getBoundingClientRect();
        next.scrollBy(node.left-area.left+(node.width-next.clientWidth)/2,
                      node.top-area.top+(node.height-next.clientHeight)/2);
        if (locate) chosen.focus({preventScroll:true});
      }
    } else if (next && canvas && !canvas.isConnected && prevKey===topology) next.scrollTo(x,y);
    const positioned=locate;
    locate=false;
    if (!positioned && restore && !restore.isConnected && (!restore.hasAttribute('data-op-node') || prevKey===topology)) {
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
    if (!has(section) && !['overview','run'].includes(section)) return false;
    const d=b.dataset;
    if ((d.opRecovery || d.opMeasure) && section==='run' && s.runTab==='team') {
      const p=choice(s), t=p?.ops?.find(r=>r.id===(d.taskId||d.opMeasure));
      if (t && !p.linked && s.canControl && !s.demo && !s.readonly)
        d.opMeasure?checkUsage(p,t):recovery(p,t,d.opRecovery);
    }
    else if (d.opTab && s.project) {
      if (section!=='run' || s.runTab!==d.opTab) refresh(s.project,s.teamTask || null,false,'run',true,{runTab:d.opTab});
    }
    else if (b.id==='projectSwitch' && section==='run') controlProject(s,choice(s));
    else if (d.opResolve) resolveJob(s,d.opResolveProject,d.opResolveRoot,d.opResolve);
    else if (b.id==='opSwitch') control(s);
    else if (d.opStopLive!=null && section==='run' && s.runTab==='team') stopLive(s);
    else if (d.opLive!=null && section==='run' && s.runTab==='team' && choice(s)?.nativeLive)
      refresh(s.project,true,false,'run',true,{runTab:'team',teamOwner:choice(s).nativeLive.owner});
    else if (d.opOwner && section==='run' && ['team','meter'].includes(s.runTab) && sessions(choice(s)).some(t=>t.owner===d.opOwner))
      refresh(s.project,true,false,'run',true,{runTab:'team',teamOwner:d.opOwner});
    else if (d.opOpen) openTask(d.pid,d.opOpen,false,{group:'all'});
    else if (d.opProject) refresh(d.opProject,null,true,'overview',true);
    else if (d.opLead!=null || d.opRound!=null || Object.hasOwn(viewNames,d.opView)) {
      perspective=d.opLead!=null?'threads':d.opRound!=null?'assignments':d.opView;
      filters.node=d.opLead ?? d.opRound ?? '';
      locate=d.opLead!=null || d.opRound!=null;
      render(section,s);
    }
    else if (d.opNode!=null) {
      filters.node=d.opNode;
      render(section,s);
    } else return false;
    return true;
  }
  document.addEventListener('change',e=>{
    const field=e.target.dataset.opField;
    if (field==='teamTask' && section==='run' && state.runTab==='team') {
      const live=e.target.value===' ';
      return refresh(state.project,live?true:e.target.value || null,false,'run',true,
        {runTab:'team',teamOwner:live?selectedLive(state,choice(state))?.owner:null});
    }
    if (field==='teamOwner' && section==='run' && state.runTab==='team') {
      const owner=e.target.value;
      if (sessions(choice(state)).some(t=>t.owner===owner))
        return refresh(state.project,true,false,'run',true,{runTab:'team',teamOwner:owner});
    }
    if (!field || !Object.hasOwn(filters,field) || !has(section)) return;
    filters[field]=e.target.value;
    if (field==='project') filters.task='';
    if (field==='project' || field==='task') filters.node='';
    render(section,state);
  });
  return {names,has,render,handle,selectedLive};
})();
