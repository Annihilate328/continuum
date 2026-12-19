(function () {
    "use strict";

    const nodeLabels = {
        plan: "规划",
        a: "开发分支 A",
        b: "开发分支 B",
        c: "开发分支 C",
        d: "开发分支 D",
        review: "验收",
    };
    const queueLabels = {
        waiting: "排队中",
        admitted: "已放行",
        cancelled: "队列已取消",
    };
    const turnLabels = {
        queued: "回合等待执行",
        starting: "回合启动中",
        running: "回合进行中",
        unknown: "回合状态未知",
        completed: "回合已结束，交付待核对",
        failed: "执行失败",
    };
    const reviewLabels = {
        missing_job: "回合待核对（缺少回执）",
        ambiguous_request: "回合待核对（关联不唯一）",
        node_mismatch: "回合待核对（阶段或分支不符）",
    };
    const entities = {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
    };

    function escapeHtml(value) {
        return String(value).replace(/[&<>"']/g, (character) => entities[character]);
    }

    function describeTurn(step) {
        if (step.review_reason !== null) {
            return reviewLabels[step.review_reason];
        }
        if (step.status !== null) {
            return turnLabels[step.status];
        }
        return step.state === "admitted" ? "回合待核对" : "暂无回合记录";
    }

    function renderStep(step) {
        return `<li class="run-step">
            <strong>原队号 ${escapeHtml(step.seq)} · ${escapeHtml(nodeLabels[step.node])}</strong>
            <span>${escapeHtml(queueLabels[step.state])}</span>
            <span>${escapeHtml(describeTurn(step))}</span>
            <span>非缓存 token ${escapeHtml(step.used ?? "未记录")}</span>
            <span>缓存 token ${escapeHtml(step.cached ?? "未记录")}</span>
        </li>`;
    }

    function renderResumption(record) {
        const queueLabel = record.verified ? "已接回原队号" : "记录中的原队号";
        const queue = record.queue_numbers.length > 0
            ? `${queueLabel} ${escapeHtml(record.queue_numbers.join("、"))}`
            : "记录中缺少原队号";
        const retained = record.verified
            ? `已保留 ${escapeHtml(record.retained_count)} 个已结束回合`
            : "保留回合数待核对";
        const issues = record.issues.length > 0
            ? `<ul>${record.issues.map((issue) => `<li>${escapeHtml(issue)}</li>`).join("")}</ul>`
            : "";
        return `<p><strong>${escapeHtml(record.message)}</strong>
            保存事件 ${escapeHtml(record.checkpoint)}，接续事件 ${escapeHtml(record.event)}。
            ${queue}，${retained}。
        </p>${issues}`;
    }

    function render(status) {
        const recap = status.resumptions.length > 0
            ? status.resumptions.map(renderResumption).join("")
            : `<p>${escapeHtml(status.no_resumption_message)}</p>`;
        const steps = status.steps.length > 0
            ? `<ul>${status.steps.map(renderStep).join("")}</ul>`
            : "<p>暂无执行步骤。</p>";
        return `<div class="run-timeline"><div class="run-recap">${recap}</div>${steps}</div>`;
    }

    window.RunDetails = {render};
}());
