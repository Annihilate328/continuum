(() => {
    "use strict";

    const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

    function escapeText(value) {
        return String(value).replace(/[&<>"']/g, character => entities[character]);
    }

    function renderCheck(title, { passed, issues }) {
        const reasons = issues.length
            ? `<ul>${issues.map(issue => `<li>${escapeText(issue)}</li>`).join("")}</ul>`
            : "";
        return `<p>${escapeText(title)}：<strong>${passed === true ? "通过" : "未通过"}</strong></p>${reasons}`;
    }

    function renderModelChange({ change, proposedModel, decision }) {
        if (change === "unchanged") return "";

        const origin = change === "added" ? "新增分支" : `原建议 ${escapeText(proposedModel)}`;
        const confirmation = Number.isInteger(decision) && decision > 0
            ? `确认编号 ${escapeText(decision)}`
            : "缺少有效确认编号";
        return ` <small>（${origin}，${confirmation}）</small>`;
    }

    function renderBranch({ key, depends }, boundaryBranch) {
        if (!boundaryBranch || boundaryBranch.key !== key) {
            throw new Error("执行次序与模型隔离的分支编号不一致");
        }

        const { actualModel, readonlyCount, used, cached } = boundaryBranch;
        const prerequisites = depends.length
            ? escapeText(depends.map(upstream => upstream.toUpperCase()).join("、"))
            : "可直接开始";
        return `<tr><th>${escapeText(key.toUpperCase())}</th><td>${prerequisites}</td>`
            + `<td>${escapeText(actualModel)}${renderModelChange(boundaryBranch)}</td>`
            + `<td>${escapeText(readonlyCount)}</td><td>${escapeText(used)}</td><td>${escapeText(cached)}</td></tr>`;
    }

    function render(order, boundary) {
        if (order.branches.length !== boundary.branches.length) {
            throw new Error("执行次序与模型隔离的分支数量不一致");
        }

        const pairs = order.pairs.map(({ left, right, hostSeconds }) =>
            `${escapeText(left.toUpperCase())} 与 ${escapeText(right.toUpperCase())}（宿主重合 ${escapeText(hostSeconds)} 秒）`);
        const rows = order.branches.map((branch, index) => renderBranch(branch, boundary.branches[index])).join("");

        return '<section class="execution-view"><h4>分支执行核对</h4>'
            + '<p>仅统计各开发分支的末次执行。</p>'
            + renderCheck("执行次序", order)
            + renderCheck("模型与隔离", boundary)
            + `<p>并行峰值 ${escapeText(order.peak)} 人，并行上限 ${escapeText(order.limit)} 人。</p>`
            + `<p>实测并行：${pairs.length ? pairs.join("、") : "无重合"}</p>`
            + '<table><thead><tr><th>分支</th><th>直接前置</th><th>实际模型</th>'
            + '<th>只读交接文件数</th><th>非缓存 token</th><th>缓存 token</th></tr></thead>'
            + `<tbody>${rows}</tbody></table></section>`;
    }

    window.ExecutionView = { render };
})();
