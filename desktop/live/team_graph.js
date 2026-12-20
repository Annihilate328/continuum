'use strict';

window.TeamGraph = (() => {
  const labels = {
    plan: '主控', a: '分支 A', b: '分支 B', c: '分支 C', d: '分支 D', review: '验收',
  };
  const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const escape = value => String(value).replace(/[&<>"']/g, char => entities[char]);
  const diagram = '.team-graph--diagram';

  function render(f, card, list, roles = labels) {
    const keys = Object.keys(labels).filter(key => Object.hasOwn(f.nodes, key));
    const outgoing = new Map(keys.map(key => [key, []]));
    const edges = keys.flatMap(to => f.nodes[to].depends.map(from => {
      outgoing.get(from).push(to);
      return `data-from="${escape(from)}" data-to="${to}"`;
    }));

    const tiers = [];
    const ranks = new Map();
    function rank(key) {
      if (!ranks.has(key)) {
        ranks.set(key, Math.max(0, ...f.nodes[key].depends.map(from => rank(from) + 1)));
      }
      return ranks.get(key);
    }
    for (const key of keys) {
      (tiers[rank(key)] ??= []).push(key);
    }

    const names = links => links.map(key => escape(roles[key] || labels[key])).join('、') || '无';
    const renderNode = key => `<div class="team-graph__node" data-team-graph-node="${key}">
      ${card(key)}
      <div class="team-graph__relations">
        <strong>${escape(roles[key] || labels[key])}</strong>
        <span>前置 ${names(f.nodes[key].depends)}</span>
        <span>交给 ${names(outgoing.get(key))}</span>
      </div>
    </div>`;

    if (list) {
      return `<div class="team-graph team-graph--list">
        <div class="team-graph__list">${tiers.flat().map(renderNode).join('')}</div>
        <div hidden>${edges.map(edge => `<span ${edge}></span>`).join('')}</div>
      </div>`;
    }

    const columns = Math.max(...tiers.map(layer => layer.length));
    const planning = keys.length === 1
      ? `<p class="team-graph__planning">${escape(f.reason || '主控读取目标后将生成真实分支')}</p>`
      : '';
    return `<div class="team-graph team-graph--diagram team-graph--columns-${columns}">
      <svg class="team-graph__wires" aria-hidden="true" focusable="false">
        ${edges.map(edge => `<path ${edge}></path>`).join('')}
      </svg>
      <div class="team-graph__layers">${tiers.map(layer =>
        `<div class="team-graph__level">${layer.map(renderNode).join('')}</div>`).join('')}
      </div>
      ${planning}
    </div>`;
  }

  function syncDiagram(root) {
    const svg = root.querySelector('.team-graph__wires');
    if (!svg.children.length) return;
    const origin = svg.getBoundingClientRect();
    if (!origin.width || !origin.height) return;

    const levels = Array.from(root.querySelectorAll('.team-graph__level'));
    const horizontal = window.getComputedStyle(levels[0]).flexDirection === 'row';
    const nodes = new Map();
    const localBox = element => {
      const { left, right, top, bottom } = element.getBoundingClientRect();
      return { left: left - origin.left, right: right - origin.left,
        top: top - origin.top, bottom: bottom - origin.top };
    };
    const rows = levels.map((level, row) => {
      for (const element of level.children) {
        nodes.set(element.dataset.teamGraphNode, {
          ...localBox(element), row, inputs: 0, outputs: 0,
        });
      }
      return { ...localBox(level), tracks: 0 };
    });
    const rail = Math.max(...Array.from(nodes.values(), node => node.right));
    let detours = 0;
    const connections = Array.from(svg.children, path => {
      const source = nodes.get(path.dataset.from);
      const target = nodes.get(path.dataset.to);
      const connection = { path, source, target, output: source.outputs++, input: target.inputs++ };
      if (horizontal) {
        connection.exit = rows[source.row].tracks++;
        if (target.row > source.row + 1) {
          connection.entry = rows[target.row - 1].tracks++;
          connection.detour = detours++;
        }
      }
      return connection;
    });

    // Row gaps carry horizontal segments, and the side gutter bypasses intermediate rows.
    const trackY = (row, track) => {
      const { bottom, tracks } = rows[row];
      const gap = rows[row + 1].top - bottom;
      return Math.round(bottom + 7 + (gap - 14) * (track + 0.5) / tracks);
    };
    const portX = (node, index, count) =>
      Math.round((node.left + node.right) / 2 + 12 * (index - (count - 1) / 2));
    const railX = index => Math.round(rail + 7 + 2.4 * index);

    for (const [index, edge] of connections.entries()) {
      const { path, source, target, output, input } = edge;
      let d;
      if (horizontal) {
        const x1 = portX(source, output, source.outputs);
        const x2 = portX(target, input, target.inputs);
        const y = Math.round(target.top) - 1;
        d = `M${x1} ${Math.round(source.bottom) + 1} V${trackY(source.row, edge.exit)}`;
        if (edge.detour !== undefined) {
          d += ` H${railX(edge.detour)} V${trackY(target.row - 1, edge.entry)}`;
        }
        d += ` H${x2} V${y} M${x2 - 3} ${y - 5} L${x2} ${y} L${x2 + 3} ${y - 5}`;
      } else {
        const y1 = Math.round(source.bottom) - 15 - 8 * output;
        const y2 = Math.round(target.top) + 15 + 8 * input;
        const x = Math.round(target.right) + 1;
        d = `M${Math.round(source.right) + 1} ${y1} H${railX(index)} V${y2} H${x}` +
          ` M${x + 5} ${y2 - 3} L${x} ${y2} L${x + 5} ${y2 + 3}`;
      }
      if (path.getAttribute('d') !== d) path.setAttribute('d', d);
    }
  }

  function sync(container) {
    if (!container) return;
    if (container.matches?.(diagram)) {
      syncDiagram(container);
    } else {
      container.querySelectorAll(diagram).forEach(syncDiagram);
    }
  }

  return { render, sync };
})();
