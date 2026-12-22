'use strict';

// A fixed-size layout keeps links in the same coordinate system as their cards.
// Only the finished diagram is scaled. The original router also serves the board.
window.MonitorGraph = (() => {
  let active;
  function markup() {
    return `<section class="chart" aria-labelledby="chartTitle">
      <div class="bar graph-head">
        <h3 id="chartTitle"></h3>
        <div class="tools" role="group" aria-label="协作图缩放">
          <button data-map="out" aria-label="缩小" title="缩小">${icon('minus',16)}</button>
          <output aria-label="缩放比例"></output>
          <button data-map="in" aria-label="放大" title="放大">${icon('plus',16)}</button>
          <button data-map="fit" title="适应窗口" aria-label="适应窗口">适应</button>
          <button data-map="expand" title="全屏查看" aria-label="全屏查看">${icon('expand',16)}</button>
        </div>
      </div>
      <div class="viewport" tabindex="0" role="group" aria-label="滚轮缩放，拖动平移，点击查看分工。按加减键缩放，按 0 适应窗口。"></div>
    </section>`;
  }

  function sequence(d) {
    const host = {title:'主控', model:d.lead?.model, effort:d.lead?.effort, status:d.returned ? 'completed' : null};
    const nodes = [host, ...d.jobs.map(job => ({title:job.title, caption:job.title.split(' ')[0], latest:job}))];
    return Object.fromEntries(nodes.map((node,i) => [String(i), {...node, depends:i ? [String(i-1)] : []}]));
  }

  function card(nodes, key) {
    const n = nodes[key], j = n.latest;
    const status = j ? j.verdict || j.status : n.status;
    const model = j?.actual || j?.requested || n.model;
    const text = j && !j.actual ? '请求 ' : !j && !n.effort ? '预设 ' : '';
    return `<button class="work-node" data-node="${esc(key)}" title="${esc(n.title)} · ${label(model)}" aria-haspopup="dialog">
      <strong>${esc(n.caption || n.title)}</strong>
      <span><span class="model-name">${text}${label(model).replace(/^(GPT-[\d.]+ )/, '<span>$1</span>')}</span>${status ? pill(status) : ''}</span></button>`;
  }

  function render(nodes, flow) {
    if (flow) return TeamGraph.render(flow, key => card(nodes, key), false,
      Object.fromEntries(Object.entries(nodes).map(([k,n]) => [k,n.title])));
    // A dialogue records a sequence of real turns, not a planned dependency tree.
    const keys = Object.keys(nodes);
    return `<div class="team-graph team-graph--diagram">
      <svg class="team-graph__wires" aria-hidden="true">${keys.slice(1).map((k,i) =>
        `<path data-from="${i}" data-to="${k}"></path>`).join('')}</svg>
      <div class="team-graph__layers">${keys.map(k =>
        `<div class="team-graph__level"><div class="team-graph__node" data-team-graph-node="${k}">
          ${card(nodes,k)}</div></div>`).join('')}</div></div>`;
  }

  function inspect(nodes, key, ordered) {
    const node = nodes[key], job = node.latest;
    const names = keys => keys.map(k => esc(nodes[k].title)).join('、') || '无';
    const next = Object.keys(nodes).filter(k => nodes[k].depends.includes(key));
    modal(node.title, (job ? `<div class="row">${pill(job.verdict || job.status)}
      <time>${date(job.updated)} · ${elapsed(job)}</time></div>${jobLine(job,true)}
      <p class="copy">${esc(node.finding || job.summary || job.progress)}</p>` :
      `<p>${node.effort ? '主控模型' : '预设模型'} ${modelReport(node.model,node.effort)}</p>`)
      + (node.objective ? `<details><summary>工作要求</summary><p class="copy">${esc(node.objective)}</p></details>` : '')
      + (node.check ? `<details><summary>检查依据</summary><p class="copy">${esc(node.check)}</p></details>` : '')
      + (node.feedback ? `<p>${esc(node.feedback)}</p>` : '')
      + `<dl><dt>${ordered ? '上一回合' : '前置工作'}</dt><dd>${names(node.depends)}</dd>
        <dt>${ordered ? '下一回合' : '交给'}</dt><dd>${names(next)}</dd></dl>`);
  }

  function attach(detail, same) {
    const last = same && active?.position();
    active?.destroy(last?.full);
    const chart = $('detail').querySelector('.chart');
    if (!chart || !detail) return;
    const screen = $('screen'), box = chart.querySelector('.viewport');
    const nodes = detail.graph?.nodes || sequence(detail);
    const heading = $('chartTitle');
    heading.textContent = detail.graph ? '协作关系' : '实际执行顺序';
    box.innerHTML = render(nodes, detail.graph);
    const stage = box.firstElementChild, layers = [...stage.querySelectorAll('.team-graph__level')];
    const cols = Math.max(...layers.map(el => el.children.length));
    const expand = chart.querySelector('[data-map=expand]');
    const slot = chart.parentNode, anchor = chart.nextSibling;
    if (last?.full) screen.replaceChildren(chart);
    let width, height, scale, fit, x, y, start, drag, lastWidth, lastHeight;
    const clamp = (value,low,high) => Math.max(low, Math.min(high,value));
    function draw() {
      const limit = (offset,size,frame) => size <= frame ? (frame-size)/2 : clamp(offset,frame-size,0);
      x = limit(x, width*scale, box.clientWidth);
      y = limit(y, height*scale, box.clientHeight);
      stage.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
      chart.querySelector('output').textContent = Math.round(scale*100) + '%';
      chart.querySelector('[data-map=in]').disabled = scale >= 3;
      chart.querySelector('[data-map=out]').disabled = scale <= Math.min(.5,fit);
      box.classList.toggle('movable', width*scale > box.clientWidth+1 || height*scale > box.clientHeight+1);
    }
    function layout(force = false) {
      const w = box.clientWidth, h = screen.open ? box.clientHeight : slot.clientHeight;
      if (!w || (!force && w === lastWidth && h === lastHeight)) return;
      lastWidth = w; lastHeight = h;
      const across = cols === 1 && layers.length > 1 && w >= layers.length*(detail.graph ? 170 : 74);
      const count = across ? layers.length : cols;
      const tight = across && w < count*150;
      const slim = across && w < count*112;
      const gap = slim ? 13 : across && !tight ? 22 : 16;
      const margin = cols > 1 ? w < 400 ? 24 : 34 : tight ? 8 : 12;
      const vertical = !detail.graph && !across;
      const size = clamp(Math.floor((w-margin*2+gap)/count)-gap, slim ? 66 : tight ? 96 : 121,
        across ? 194 : vertical ? 294 : 218);
      stage.style.setProperty('--card', size+'px');
      stage.style.setProperty('--lane',gap+'px');
      stage.style.setProperty('--team-graph-gutter', margin+'px');
      stage.classList.toggle('across', across);
      stage.classList.toggle('compact', size < 177);
      stage.classList.toggle('slim', slim);
      stage.classList.toggle('vertical', vertical);
      stage.classList.toggle('short', !screen.open && !vertical && h < 475 && layers.length > 2);
      stage.style.width = count*(size+gap) - gap + 2*margin+'px';
      stage.style.transform = 'none';
      width = stage.offsetWidth;
      height = stage.offsetHeight;
      TeamGraph.sync(stage);
      if (!screen.open) {
        // Fit the complete diagram even when the detail panel is short.
        const top = box.getBoundingClientRect().top-slot.getBoundingClientRect().top+slot.scrollTop;
        const maxHeight = matchMedia('(max-width:780px)').matches ? 405 :
          clamp(h-top-10, vertical ? Math.min(height, 365) : 215, 480);
        box.style.height = Math.ceil(Math.min(height, height*w/width, maxHeight))+'px';
      }
      fit = Math.min(box.clientWidth/width, box.clientHeight/height, screen.open ? 1.6 : 1);
      scale = fit;
      x = (box.clientWidth-width*scale)/2;
      y = (box.clientHeight-height*scale)/2;
      draw();
    }
    function zoom(factor, px = box.clientWidth/2, py = box.clientHeight/2) {
      const next = clamp(scale*factor, Math.min(.5,fit), 3);
      if (next === scale) return false;
      x = px-(px-x)*next/scale;
      y = py-(py-y)*next/scale;
      scale = next;
      draw();
      return true;
    }
    function full(on) {
      if (on) {
        screen.append(chart);
        if (!screen.open) screen.showModal();
      } else {
        if (screen.open) screen.close();
        if (slot.isConnected && chart.parentNode === screen) slot.insertBefore(chart, anchor?.isConnected ? anchor : null);
      }
      expand.innerHTML = icon(on ? 'collapse' : 'expand',16);
      expand.setAttribute('aria-label', expand.title = on ? '退出全屏' : '全屏查看');
      if (!$('modal').open) expand.focus({preventScroll:true});
      layout(true);
    }
    screen.oncancel = e => { e.preventDefault(); full(false); };
    chart.onclick = e => {
      const btn = e.target.closest('button');
      if (!btn || drag) return;
      const action = btn.dataset.map;
      if (action === 'expand') full(!screen.open);
      if (action === 'fit') layout(true);
      if (action === 'in' || action === 'out') zoom(action === 'in' ? 1.2 : 1/1.2);
      if (btn.dataset.node) inspect(nodes,btn.dataset.node,!detail.graph);
    };
    box.onwheel = e => {
      if (e.ctrlKey || e.metaKey || !e.deltaY) return;
      const b = box.getBoundingClientRect();
      if (zoom(e.deltaY < 0 ? 1.12 : 1/1.12, e.clientX-b.left,e.clientY-b.top)) e.preventDefault();
    };
    box.onpointerdown = e => {
      if (e.button || !e.isPrimary) return;
      start = {x,y,px:e.clientX,py:e.clientY,id:e.pointerId};
      drag = false;
    };
    box.onpointermove = e => {
      if (!start || start.id !== e.pointerId || !(e.buttons&1) || !box.classList.contains('movable')) return;
      const dx = e.clientX-start.px, dy = e.clientY-start.py;
      if (!drag && Math.hypot(dx,dy) < 5) return;
      if (!drag) box.setPointerCapture(e.pointerId);
      drag = true;
      x = start.x+dx; y = start.y+dy;
      draw();
    };
    box.onpointerup = box.onpointercancel = () => {
      start = null;
      if (drag) setTimeout(() => { drag = false; },0);
    };
    box.onfocusin = e => {
      if (box.classList.contains('movable') && e.target.matches('button:focus-visible')) {
        const a = e.target.getBoundingClientRect(), frame = box.getBoundingClientRect();
        x += Math.max(0,frame.left-a.left+4) - Math.max(0,a.right-frame.right+4);
        y += Math.max(0,frame.top-a.top+4) - Math.max(0,a.bottom-frame.bottom+4);
        draw();
      }
    };
    box.onkeydown = e => {
      if (e.metaKey || e.altKey || e.ctrlKey) return;
      if (['+','=','-'].includes(e.key)) zoom(e.key === '-' ? 1/1.2 : 1.2);
      else if (e.key === '0') layout(true);
      else if (e.key.startsWith('Arrow') && box.classList.contains('movable')) {
        x += e.key === 'ArrowRight' ? -36 : e.key === 'ArrowLeft' ? 36 : 0;
        y += e.key === 'ArrowDown' ? -36 : e.key === 'ArrowUp' ? 36 : 0;
        draw();
      } else return;
      e.preventDefault();
    };
    const resize = new ResizeObserver(() => layout());
    resize.observe(box);
    resize.observe(slot);
    if (last?.full) full(true);
    else layout();
    if (last && last.shape === shape() && last.scale && !last.fitted) {
      scale = Math.max(Math.min(.5,fit), last.scale);
      x = last.x; y = last.y;
      draw();
    }
    const node = last?.focus;
    if (node) [...box.querySelectorAll('[data-node]')].find(b => b.dataset.node === node)?.focus({preventScroll:true});
    function shape() { return JSON.stringify(Object.keys(nodes).map(k => [k,nodes[k].depends])); }
    active = {
      position: () => ({scale,x,y,shape:shape(),fitted:scale === fit,full:screen.open,
        focus:chart.contains(document.activeElement) && document.activeElement.dataset.node}),
      destroy(keep) {
        resize.disconnect();
        active = null;
        if (keep) return;
        if (screen.open) screen.close();
        screen.replaceChildren();
        screen.oncancel = null;
      }
    };
  }

  return {markup, attach};
})();
