'use strict';

window.TeamGraph = (() => {
  function render(nodes, card, flow) {
    // Preserve the original branch order. Dialogue turns are already chronological.
    const keys = flow ? ['plan', 'a', 'b', 'c', 'd', 'review'].filter(k => Object.hasOwn(nodes,k)) : Object.keys(nodes);
    const tiers = [];
    const ranks = new Map();
    function rank(key) {
      if (!ranks.has(key)) {
        ranks.set(key, Math.max(0, ...nodes[key].depends.map(from => rank(from) + 1)));
      }
      return ranks.get(key);
    }
    keys.forEach((key,i) => (tiers[flow ? rank(key) : i] ??= []).push(key));
    const edges = keys.flatMap(to => nodes[to].depends.map(from =>
      `<path data-from="${esc(from)}" data-to="${esc(to)}"></path>`));
    const renderNode = key => `<div class="team-graph__node" data-team-graph-node="${esc(key)}">${card(key)}</div>`;
    const planning = flow && keys.length === 1
      ? `<p class="team-graph__planning">${esc(flow.reason || '主控读取目标后将生成真实分支')}</p>`
      : '';
    return `<div class="team-graph team-graph--diagram">
      <svg class="team-graph__wires" aria-hidden="true" focusable="false">${edges.join('')}</svg>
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

  function sync(root) {
    const svg = root.querySelector('.team-graph__wires');
    if (!svg.children.length) return;
    const origin = svg.getBoundingClientRect();
    if (!origin.width || !origin.height) return;

    const levels = Array.from(root.querySelectorAll('.team-graph__level'));
    // Layout is chosen by the container. Transpose the horizontal layout
    // so the same port and bypass rules work when the flow turns sideways.
    const across = getComputedStyle(levels[0].parentElement).getPropertyValue('--across').trim() === '1';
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

    routeRows(edges, rows, across ? origin.height : origin.width);
    const point = (x, y) => across ? `${y} ${x}` : `${x} ${y}`;
    const advance = across ? 'H' : 'V', turn = across ? 'V' : 'H';
    for (const {path, source, target, x1, x2, bends} of edges) {
      const y = Math.round(target.top) - 1;
      let d = 'M' + point(x1, Math.round(source.bottom) + 1);
      for (const bend of bends) {
        if (bend.y !== undefined) d += ` ${advance}${bend.y} ${turn}${bend.to}`;
      }
      d += ` ${advance}${y} M${point(x2 - 3, y - 5)} L${point(x2, y)} L${point(x2 + 3, y - 5)}`;
      if (path.getAttribute('d') !== d) path.setAttribute('d', d);
    }
  }

  return { render, sync };
})();
