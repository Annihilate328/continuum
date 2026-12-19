(function () {
  "use strict";

  function readSnapshot({ event, queue, completed }, eventCounts) {
    const issues = [];
    const queueRequests = new Set(queue.map(({ request_id }) => request_id));
    const queueNumbers = new Set(queue.map(({ seq }) => seq));
    const completedRequests = new Set(completed);

    if (eventCounts.get(event) > 1) issues.push("事件编号重复");
    if (queue.length === 0) issues.push("队列为空");
    if (queueNumbers.size !== queue.length) issues.push("队列中有重复队号");
    if (queueRequests.size !== queue.length) issues.push("队列中有重复请求");
    if (completedRequests.size !== completed.length) issues.push("已结束回合中有重复请求");
    if (completed.some((request) => queueRequests.has(request))) {
      issues.push("同一请求同时出现在队列和已结束回合中");
    }

    return {
      event,
      queue: queue.map(({ seq, node, request_id }) => ({ seq, node, request_id })),
      completed: [...completed],
      issues,
    };
  }

  function queuesMatch(saved, resumed) {
    const savedByNumber = new Map(saved.map((entry) => [entry.seq, entry]));
    return saved.length === resumed.length && resumed.every(({ seq, node, request_id }) => {
      const original = savedByNumber.get(seq);
      return original && original.node === node && original.request_id === request_id;
    });
  }

  function completedMatch(saved, resumed) {
    const savedRequests = new Set(saved);
    return saved.length === resumed.length && resumed.every((request) => savedRequests.has(request));
  }

  function byEvent(left, right) {
    return left.event - right.event;
  }

  // checkpoints 是保存记录，resumptions 是实际接续记录，两者均按 event 升序。
  // event 是本条事件编号，checkpoint 是接续引用的保存事件编号，at 是接续时间。
  // queue 保留原队号、节点和请求标识，completed 保留记录中此前结束的请求标识。
  // issues 是待核对原因。verified 只表示保存与接续记录相符，仍需核对实际回合。
  function build({ checkpoints, resumptions }) {
    const eventCounts = new Map();
    for (const { event } of [...checkpoints, ...resumptions]) {
      eventCounts.set(event, (eventCounts.get(event) ?? 0) + 1);
    }

    const saved = checkpoints.map((record) => readSnapshot(record, eventCounts)).sort(byEvent);
    const savedByEvent = new Map(saved.map((record) => [record.event, record]));
    const firstResumptionByCheckpoint = new Map();
    const resumed = [...resumptions].sort(byEvent).map((record) => {
      const { checkpoint, at } = record;
      const snapshot = readSnapshot(record, eventCounts);
      const { issues } = snapshot;
      const original = savedByEvent.get(checkpoint);

      if (!original) {
        issues.push("找不到引用的保存记录");
      } else if (eventCounts.get(checkpoint) !== 1) {
        issues.push("引用的保存事件编号不唯一");
      } else if (checkpoint >= record.event) {
        issues.push("引用的保存事件编号须小于接续事件编号");
      } else {
        if (original.issues.length > 0) {
          issues.push("引用的保存记录待核对");
        } else if (issues.length === 0) {
          if (!queuesMatch(original.queue, snapshot.queue)) issues.push("保存和接续的队列不一致");
          if (!completedMatch(original.completed, snapshot.completed)) {
            issues.push("保存和接续的已结束回合不一致");
          }
        }

        const firstEvent = firstResumptionByCheckpoint.get(checkpoint);
        if (firstEvent === undefined) {
          // 已有实际接续引用时，即使记录有差异，后续引用仍需核对。
          firstResumptionByCheckpoint.set(checkpoint, record.event);
        } else if (firstEvent < record.event) {
          issues.push("同一保存记录已被较早的接续引用");
        }
      }

      return { ...snapshot, checkpoint, at, verified: issues.length === 0 };
    });

    return { checkpoints: saved, resumptions: resumed };
  }

  window.RunHistory = { build };
})();
