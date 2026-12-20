(function () {
  "use strict";

  const priorityNames = ["低（0）", "普通（1）", "高（2）"];
  const htmlEntities = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => htmlEntities[character]);
  }

  function timeKey(time) {
    // 统一秒和微秒格式，保留同一秒内的决定顺序。
    return time.includes(".") ? time : time.replace(/Z$/, ".000000Z");
  }

  function receiptHref(task) {
    return `#agent?p=${encodeURIComponent(task.project)}&t=${encodeURIComponent(task.task)}&a=${encodeURIComponent(task.agent)}&src=host`;
  }

  function describeAdmission(seat, passed) {
    if (seat.eligible.length === 1) {
      return "唯一候选";
    }
    const [winner] = seat.eligible;
    if (winner.project_busy === false && seat.eligible.some(other =>
        other.project_busy === true && other.project_id !== winner.project_id &&
        other.effective === winner.effective && other.seq < winner.seq)) {
      return "跨项目首位分配（同级项目尚未占位，优先取得首个执行位）";
    }
    if (winner.parent_busy === false && seat.eligible.some(other =>
        other.parent_busy === true && other.project_id === winner.project_id &&
        other.parent !== winner.parent && other.effective === winner.effective && other.seq < winner.seq)) {
      return "同级首位分配（已有任务占位，本任务优先分得首个执行位）";
    }
    if (passed.length > 0) {
      return `优先放行（生效优先级高于更早入队的队号 ${passed.map(({ seq }) => seq).join("、")}）`;
    }
    if (seat.eligible[0].effective === seat.eligible[1].effective) {
      if (seat.eligible.some(other => other.effective === winner.effective && other.seq < winner.seq)) {
        return "同级候选顺序发生变化，请核对当时的项目与占位";
      }
      return "同级顺序（同一生效优先级按队号放行）";
    }
    return "生效优先级领先";
  }

  function latestPriorityChange(seat, project, changes) {
    const decidedAt = timeKey(seat.at);
    for (let index = changes.length - 1; index >= 0; index -= 1) {
      const change = changes[index];
      if (change.kind === "priority" && change.project === project
          && change.task === seat.parent && timeKey(change.at) <= decidedAt) {
        // 决定与变更同一时刻时，以决定记录中的基础优先级为准。
        return change.value === seat.eligible[0].level ? change : undefined;
      }
    }
    return undefined;
  }

  function renderCandidate(candidate, seat, tasks) {
    const task = tasks[candidate.seq];
    const result = candidate.seq === seat.seq ? "，获准" : "";
    const availability = candidate.parent_busy === true ? "，主任务已有占位" :
      candidate.parent_busy === false ? "，主任务尚未占位" : "";
    const promotion = candidate.effective > candidate.level ? "，等待晋级" : "";
    return `<li>队号 ${escapeHtml(candidate.seq)} · ${escapeHtml(task.name)} / ${escapeHtml(task.task)}
      （基础 ${escapeHtml(priorityNames[candidate.level])}，生效 ${escapeHtml(priorityNames[candidate.effective])}${escapeHtml(promotion + availability + result)}）</li>`;
  }

  function renderDecision(seat, changes, tasks, passed) {
    const task = tasks[seat.seq];
    const admitted = seat.eligible[0];
    const summary = [describeAdmission(seat, passed)];
    const change = latestPriorityChange(seat, task.project, changes);
    if (change) {
      summary.push(`优先级变化（基础 ${priorityNames[change.before]} → ${priorityNames[change.value]}）`);
    }
    if (admitted.effective > admitted.level) {
      summary.push(`等待晋级（${priorityNames[admitted.level]} → ${priorityNames[admitted.effective]}）`);
    }
    if (task.status === "interrupted") {
      summary.push("宿主中断");
    }

    return `<details data-log="${escapeHtml(`decision-${seat.seq}`)}">
      <summary>队号 ${escapeHtml(seat.seq)} · ${escapeHtml(task.name)} / ${escapeHtml(task.task)} · ${escapeHtml(summary.join(" · "))}</summary>
      <dl>
        <dt>基础优先级</dt><dd>${escapeHtml(priorityNames[admitted.level])}</dd>
        <dt>生效优先级</dt><dd>${escapeHtml(priorityNames[admitted.effective])}</dd>
        <dt>决定时间</dt><dd>${escapeHtml(seat.at)}</dd>
        <dt>放行时间</dt><dd>${escapeHtml(seat.admitted_at)}</dd>
        <dt>决定前已占位 / 上限</dt><dd>${escapeHtml(seat.occupied)} / ${escapeHtml(seat.limit)}</dd>
      </dl>
      <p>合格候选</p>
      <ol>${seat.eligible.map((candidate) => renderCandidate(candidate, seat, tasks)).join("")}</ol>
      <p><a href="${escapeHtml(receiptHref(task))}">查看回执</a></p>
    </details>`;
  }

  function renderChange(change) {
    const capacity = change.kind === "capacity";
    const kind = capacity ? "全局执行位调整" : "主任务优先级调整";
    const before = capacity ? change.before : priorityNames[change.before];
    const after = capacity ? change.value : priorityNames[change.value];
    const scope = capacity
      ? "全局后续放行"
      : `项目 ${change.project} 的主任务 ${change.task} 及其分支，既有占位继续`;
    const continuation = capacity && change.value < change.before
      ? "。缩容后原有占位继续，占用低于新上限后可继续放行"
      : "";
    return `<li>${escapeHtml(change.at)} · ${escapeHtml(kind)} · ${escapeHtml(before)} → ${escapeHtml(after)}
      · 当时占用 ${escapeHtml(change.occupied)} · 影响范围 ${escapeHtml(scope + continuation)}</li>`;
  }

  function render(view) {
    const { seats, changes, tasks } = view;
    let priorityReleases = 0;
    let peak = 0;
    const orderedSeats = seats.map((seat) => ({ seat, at: timeKey(seat.at) }));
    orderedSeats.sort((first, second) => second.at.localeCompare(first.at));
    const decisions = orderedSeats.map(({ seat }) => {
      const effective = seat.eligible[0].effective;
      const passed = seat.eligible.filter((candidate) => (
        candidate.seq < seat.seq && candidate.effective < effective
      ));
      if (passed.length > 0) {
        priorityReleases += 1;
      }
      peak = Math.max(peak, seat.occupied + 1);
      return renderDecision(seat, changes, tasks, passed);
    });

    return `<section class="decision-log">
      <h2>调度决定</h2>
      <p>调度次数 ${escapeHtml(seats.length)} · 优先放行次数 ${escapeHtml(priorityReleases)} · 峰值占位 ${escapeHtml(peak)}</p>
      ${decisions.length ? decisions.join("") : "<p>暂无调度记录。</p>"}
      <h3>调度变更</h3>
      ${changes.length ? `<ul>${changes.map(renderChange).join("")}</ul>` : "<p>暂无调度变更。</p>"}
    </section>`;
  }

  window.DecisionView = { render };
}());
