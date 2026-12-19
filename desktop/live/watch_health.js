(function () {
  "use strict";

  const zonedTimestamp = /^(\d{4}-\d{2}-\d{2})T\d{2}:\d{2}(?::\d{2}(?:\.(\d+))?)?(?:Z|[+-]\d{2}:?\d{2})$/i;
  const stalledAfterSeconds = 300;

  function parseTimestamp(value) {
    const match = typeof value === "string" && zonedTimestamp.exec(value);
    if (!match) return null;

    const [, day, fraction = ""] = match;
    const milliseconds = Date.parse(value);
    const calendarDay = new Date(`${day}T00:00:00Z`);
    if (!Number.isFinite(milliseconds) || !Number.isFinite(calendarDay.getTime()) ||
        !calendarDay.toISOString().startsWith(`${day}T`)) {
      return null;
    }

    return { milliseconds, remainder: fraction.slice(3).replace(/0+$/, "") };
  }

  function measureAge(nowValue, updatedValue) {
    const now = parseTimestamp(nowValue);
    const updated = parseTimestamp(updatedValue);
    if (!now || !updated) return null;

    // 宿主可能提供微秒，先对完整时间差取整到毫秒，避免提前判定停滞。
    let elapsed = now.milliseconds - updated.milliseconds;
    if (now.remainder < updated.remainder) elapsed -= 1;
    return elapsed < 0 ? null : Math.floor(elapsed / 1000);
  }

  function inspect(snapshot) {
    const { now, job, offline, ended, approval, held, paused, restart, standby, ready, waiting } = snapshot;
    const age = measureAge(now, job?.updated_at);
    const status = job?.status;
    const inFlight = status === "queued" || status === "starting" || status === "running";
    const result = (kind, level, action, title, detail) => ({ kind, level, action, title, detail, age });

    if (offline) {
      return result("offline", "warn", "reconnect", "连接中断", "请重新连接管理台后核对最新状态。");
    }
    if (ended) {
      return result("closed", "quiet", "none", "已结案", "此项工作已结案。");
    }
    if (status === "unknown") {
      return result("unknown", "danger", "verify", "状态待确认", "请核对原执行记录，勿重发。");
    }
    if (approval) {
      return result("approval", "warn", "decide", "待审批", "请你本人核对审批请求。");
    }
    if (status === "failed" || held) {
      return result("blocked", "danger", "inspect", "执行受阻", "请人工核对执行记录并确认原因。");
    }
    if (paused) {
      return result("paused", "info", "inspect", "已暂停", "请核对当前的暂停范围。");
    }
    if (restart) {
      return result("restart", "warn", "inspect", "重启提示", "请核对管理台的重启提示及当前状态。");
    }
    if (standby && ready) {
      return result("saved", "info", "none", "待命就绪", "管理台已进入待命并显示就绪。");
    }
    if (inFlight && age === null) {
      return result("unmeasured", "warn", "inspect", "更新时间不明", "请核对管理台读取时间和宿主更新时间。");
    }
    if (inFlight && age >= stalledAfterSeconds) {
      return result("stalled", "warn", "inspect", "长时间未更新", "请核对宿主进展，勿因长时间未更新判定失败或自动重试。");
    }
    if (inFlight) {
      return result("active", "quiet", "none", "执行在途", "等待宿主更新执行进展。");
    }
    if (standby) {
      return result("draining", "info", "none", "等待待命就绪", "管理台正在等待待命就绪。");
    }
    if (waiting) {
      return result("waiting", "info", "none", "排队中", "当前有排队记录等待处理。");
    }
    return result("quiet", "quiet", "none", "无异常提示", "当前没有需要处理的执行提示。");
  }

  window.WatchHealth = { inspect };
}());
