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

  // Keep bypasses close to the cards they actually pass. The longer of two
  // nested routes must stay outside the shorter one, even at a shared input.
  function routeRows(edges, rows, width) {
    const span = edge => edge.target.row - edge.source.row;
    const bypasses = edges.filter(edge => span(edge) > 1).sort((a, b) => span(a) - span(b));
    const sides = [[], []];
    for (const edge of bypasses) {
      const { source, target } = edge;
      const between = rows.slice(source.row + 1, target.row);
      const left = Math.min(...between.map(row => row.left));
      const right = Math.max(...between.map(row => row.right));
      const offset = source.center + target.center - left - right;
      const useRight = Math.abs(offset) < 1 ? sides[0].length > sides[1].length : offset > 0;
      const side = useRight ? 1 : 0;
      const inner = sides[side].filter(other =>
        other.source.row < target.row && source.row < other.target.row);
      edge.rail = Math.round(useRight
        ? Math.min(width - 5, Math.max(right + 20, ...inner.map(other => other.rail + 10)))
        : Math.max(5, Math.min(left - 20, ...inner.map(other => other.rail - 10))));
      sides[side].push(edge);
    }

    // Sort both ends geometrically. A direct dependency enters between the
    // bypasses regardless of the order of the dependencies in the ledger.
    function ports(node, links, peer, key) {
      const position = edge => edge.rail ?? edge[peer].center;
      links.sort((a, b) => position(a) - position(b));
      const straight = links.findIndex(edge => Math.abs(position(edge) - node.center) < 1);
      const middle = straight < 0 ? (links.length - 1) / 2 : straight;
      const slots = Math.max(middle, links.length - 1 - middle, 1);
      const step = Math.min(24, (node.right - node.left - 32) / (2 * slots));
      for (const [index, edge] of links.entries()) {
        const x = Math.round(node.center + step * (index - middle));
        // Avoid a short dogleg when a port already lines up with the side lane.
        edge[key] = edge.rail !== undefined && Math.abs(edge.rail - x) < 10 ? edge.rail : x;
      }
    }
    for (const row of rows) {
      for (const node of row.cards) {
        ports(node, node.inputs, 'source', 'x2');
        ports(node, node.outputs, 'target', 'x1');
      }
    }
    const turn = (row, from, to) => {
      const bend = { from, to, low: Math.min(from, to), high: Math.max(from, to) };
      if (from !== to) rows[row].turns.push(bend);
      return bend;
    };
    for (const edge of edges) {
      const { source, target, rail } = edge;
      edge.bends = [turn(source.row, edge.x1, rail ?? edge.x2)];
      if (rail !== undefined) edge.bends.push(turn(target.row - 1, rail, edge.x2));
    }

    // Disjoint turns share the middle of a gap. For overlapping turns the
    // outside source bends first, before the inner one can cross its stem.
    for (const [index, row] of rows.entries()) {
      if (!row.turns.length) continue;
      const lanes = [];
      const order = bend => bend.to < bend.from ? bend.from : -bend.from;
      row.turns.sort((a, b) => order(a) - order(b));
      for (const bend of row.turns) {
        let slot = lanes.findIndex(lane => lane.every(b => b.high < bend.low || b.low > bend.high));
        if (slot === -1) slot = lanes.length;
        (lanes[slot] ??= []).push(bend);
      }
      const bottom = row.bottom, gap = rows[index + 1].top - bottom;
      lanes.forEach((lane, i) => {
        for (const bend of lane) bend.y = Math.round(bottom + gap * (i + 1) / (lanes.length + 1));
      });
    }
  }

  function syncDiagram(root) {
    const svg = root.querySelector('.team-graph__wires');
    if (!svg.children.length) return;
    const origin = svg.getBoundingClientRect();
    if (!origin.width || !origin.height) return;

    const levels = Array.from(root.querySelectorAll('.team-graph__level'));
    // Layout is chosen by the container. Transpose the horizontal layout
    // so the same port and bypass rules work when the flow turns sideways.
    const across = getComputedStyle(levels[0].parentElement).getPropertyValue('--across').trim() === '1';
    const stacked = !across && getComputedStyle(levels[0]).flexDirection === 'column';
    const nodes = new Map();
    const rows = levels.map((level, row) => {
      const cards = Array.from(level.children, element => {
        const rect = element.getBoundingClientRect();
        const left = rect.left - origin.left, right = rect.right - origin.left;
        const top = rect.top - origin.top, bottom = rect.bottom - origin.top;
        const box = across ? { left: top, right: bottom, top: left, bottom: right }
          : { left, right, top, bottom };
        const node = { ...box, row, inputs: [], outputs: [], center: (box.left + box.right) / 2 };
        nodes.set(element.dataset.teamGraphNode, node);
        return node;
      });
      return { cards, turns: [],
        left: Math.min(...cards.map(c => c.left)), right: Math.max(...cards.map(c => c.right)),
        top: Math.min(...cards.map(c => c.top)), bottom: Math.max(...cards.map(c => c.bottom)) };
    });
    const edges = Array.from(svg.children, path => {
      const source = nodes.get(path.dataset.from);
      const target = nodes.get(path.dataset.to);
      const edge = { path, source, target };
      source.outputs.push(edge);
      target.inputs.push(edge);
      return edge;
    });

    if (!stacked) routeRows(edges, rows, across ? origin.height : origin.width);
    const point = (x, y) => across ? `${y} ${x}` : `${x} ${y}`;
    const advance = across ? 'H' : 'V', turn = across ? 'V' : 'H';
    for (const [index, edge] of edges.entries()) {
      const { path, source, target } = edge;
      let d;
      if (!stacked) {
        const { x1, x2, bends } = edge;
        const y = Math.round(target.top) - 1;
        d = 'M' + point(x1, Math.round(source.bottom) + 1);
        for (const bend of bends) {
          if (bend.y !== undefined) d += ` ${advance}${bend.y} ${turn}${bend.to}`;
        }
        d += ` ${advance}${y} M${point(x2 - 3, y - 5)} L${point(x2, y)} L${point(x2 + 3, y - 5)}`;
      } else {
        // When a tier itself wraps to a column, route beside the cards.
        const side = index % 2 ? -1 : 1;
        const border = node => Math.round(side > 0 ? node.right : node.left) + side;
        const rail = border(source) + side * (6 + Math.floor(index / 2) * 5);
        const y1 = Math.round(source.bottom) - 15 - 8 * source.outputs.indexOf(edge);
        const y2 = Math.round(target.top) + 15 + 8 * target.inputs.indexOf(edge);
        const x = border(target);
        d = `M${border(source)} ${y1} H${rail} V${y2} H${x}` +
          ` M${x + 5 * side} ${y2 - 3} L${x} ${y2} L${x + 5 * side} ${y2 + 3}`;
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
