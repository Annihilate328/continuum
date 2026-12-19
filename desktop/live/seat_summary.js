(function () {
  "use strict";

  function indexDecisions(decisions) {
    const bySeq = new Map();
    for (const decision of decisions) {
      let byRequest = bySeq.get(decision.seq);
      if (!byRequest) {
        byRequest = new Map();
        bySeq.set(decision.seq, byRequest);
      }
      // 同一队号和请求出现多次时，无法确认唯一的历史决定。
      const requestId = decision.request_id;
      byRequest.set(requestId, byRequest.has(requestId) ? null : decision);
    }
    return bySeq;
  }

  function summarizeAdmission(seq, decision) {
    if (!decision) return null;

    const { occupied, seat_limit: seatLimit, candidates } = decision;
    const [first] = candidates;
    if (first?.seq !== seq || !Number.isInteger(occupied) ||
        !Number.isInteger(seatLimit) || occupied < 0 || occupied >= seatLimit) {
      return null;
    }

    const firstSeatPriority = first.parent_busy === false && candidates.some(candidate =>
      candidate.effective === first.effective &&
      candidate.parent !== first.parent &&
      candidate.seq < seq &&
      candidate.parent_busy === true
    );

    return {
      occupied,
      seatLimit,
      waitUs: first.wait_us,
      level: first.level,
      effective: first.effective,
      promoted: first.effective > first.level,
      parentCount: new Set(candidates.map(candidate => candidate.parent)).size,
      firstSeatPriority,
    };
  }

  /**
   * 返回 { entries }，按 seq（队号）升序保留每条记录，node 为阶段代码。
   * status 为 waiting（排队）、cancelled（已取消）、admitted（已放行）
   * 或 needs_review（放行待核对）。reason 仅在排队时保留服务理由，其余为 null。
   * admission 仅在核对通过时有值，其余为 null。occupied 和 seatLimit 分别为
   * 放行前的已占用数和当时上限，waitUs 为等待微秒数。level 和 effective 分别为
   * 原始及生效优先级（0 低、1 普通、2 高），promoted 表示生效级别提高。
   * parentCount 为同场候选的不同主任务数，包含获准者。firstSeatPriority 为 true
   * 时有优先分得本主任务首个执行位的证据，为 false 时仅表示缺少该证据。
   */
  function build(ledger) {
    const decisions = indexDecisions(ledger.decisions);
    const entries = ledger.rows.slice().sort((a, b) => a.seq - b.seq).map(row => {
      const { seq, node, state } = row;
      const reason = state === "waiting" ? row.reason : null;
      const admission = state === "admitted"
        ? summarizeAdmission(seq, decisions.get(seq)?.get(row.request_id))
        : null;
      const status = state === "admitted" && admission === null ? "needs_review" : state;
      return { seq, node, status, reason, admission };
    });
    return { entries };
  }

  window.SeatSummary = { build };
})();
