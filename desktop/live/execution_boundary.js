(() => {
    "use strict";

    const allowedModels = new Set(["gpt-6.2-sol", "gpt-6.3-astra"]);

    function checkModels(branch, decision, report) {
        const { plannedModel, proposedModel, queue, job } = branch;
        const models = [plannedModel, queue.model, job.model, job.receipts.thread.model];
        if (!models.every(model => model === plannedModel)) {
            report("最终分工、队列、回合和线程的模型不一致");
        }
        if (!models.every(model => allowedModels.has(model))) {
            report("使用了允许范围外的模型");
        }

        const change = proposedModel === null ? "added"
            : proposedModel !== plannedModel ? "changed" : "unchanged";
        if (change !== "unchanged" && !(Number.isInteger(decision) && decision > 0)) {
            report(change === "added" ? "新增分支缺少有效的手动确认编号" : "换模缺少有效的手动确认编号");
        }
        return change;
    }

    function checkIsolation({ requestId, job }, report) {
        const { thread, sandbox } = job.receipts;
        if (thread.workspace !== requestId) report("线程工作区与末次请求编号不符");
        if (thread.effort !== "high") report("线程推理强度应为 high");
        if (thread.sandbox !== "workspaceWrite") report("线程沙箱模式应为 workspaceWrite");
        if (thread.network !== false) report("线程未禁用网络");
        if (thread.reviewer !== "user") report("线程审核者应为 user");
        if (thread.provider !== "openai") report("线程提供方应为 openai");
        if (thread.login !== "chatgpt") report("线程登录方式应为 chatgpt");

        if (sandbox.workspace !== requestId) report("沙箱工作区与末次请求编号不符");
        if (sandbox.engine !== "MXC") report("沙箱引擎应为 MXC");
        if (sandbox.own_write !== true) report("沙箱未证实本分支可写");
        if (sandbox.peer_denied !== true) report("沙箱未证实已阻止访问其他分支");
        if (sandbox.main_denied !== true) report("沙箱未证实已阻止访问主工程");
        if (sandbox.network !== false) report("沙箱未禁用网络");
    }

    function matchFiles(depends, files, byKey) {
        // 每条直接依赖单独登记末次请求和路径，每个改动只能匹配一次。
        const pending = new Map();
        for (const key of depends) {
            const upstream = byKey.get(key);
            if (!upstream) throw new Error("缺少直接上游的执行记录");
            const paths = new Map(upstream.changes.map(({ path, after }) => [path, after]));
            if (paths.size !== upstream.changes.length) return false;
            pending.set(key, { requestId: upstream.requestId, paths });
        }
        for (const { branch, job, path, sha256 } of files) {
            const source = pending.get(branch);
            if (!source || source.requestId !== job || source.paths.get(path) !== sha256) {
                return false;
            }
            source.paths.delete(path);
        }
        return [...pending.values()].every(source => source.paths.size === 0);
    }

    function matchDigests(files, inputs) {
        if (files.length !== inputs.length) return false;
        // 不同路径可以有相同内容，只对新数组排序，保留重复次数。
        const expected = files.map(file => file.sha256).sort();
        const actual = [...inputs].sort();
        return expected.every((digest, index) => digest === actual[index]);
    }

    function checkHandoff({ depends, handoff }, inputs, byKey, report) {
        if (depends.length === 0) {
            if (handoff !== null) report("根分支不应有交接记录");
            if (inputs.length !== 0) report("根分支不应有只读交接文件");
            return;
        }
        if (!handoff) {
            report("缺少直接上游的交接记录");
            return;
        }
        if (!matchFiles(depends, handoff.files, byKey)) {
            report("交接文件与直接上游的末次请求、改动路径或改动后摘要未一一对应");
        }
        if (!matchDigests(handoff.files, inputs)) {
            report("只读输入与交接文件的摘要或重复次数不符");
        }
    }

    /*
     * check 接收 ExecutionTrace.build 的结果，返回 { passed, issues, branches }。
     * passed 为布尔值，全部通过时 issues 为空，否则为中文纯文本原因数组。
     * branches 按最终分工顺序排列，每项含：
     * - key 小写编号，proposedModel 同编号建议模型（新增时为 null），
     *   plannedModel 最终分工模型，actualModel 线程回执的实际模型，均为字符串。
     * - change 按建议与最终分工判定，added 为新增，changed 为换模，unchanged 为未变。
     *   decision 为新增或换模对应的手动确认编号（正整数），未变或缺失时为 null。
     * - readonlyCount 为沙箱只读输入文件数，used、cached 分别为末次回合的
     *   非缓存和缓存 token 数，三者均为整数。
     */
    function check(trace) {
        const issues = [];
        const byKey = new Map(trace.branches.map(branch => [branch.key, branch]));
        const branches = trace.branches.map(branch => {
            const { key, proposedModel, plannedModel, job } = branch;
            const { thread, sandbox } = job.receipts;
            const report = message => issues.push(`分支 ${key.toUpperCase()}：${message}`);
            const change = checkModels(branch, trace.decision, report);
            checkIsolation(branch, report);
            checkHandoff(branch, sandbox.inputs_readonly, byKey, report);
            return {
                key, proposedModel, plannedModel, actualModel: thread.model, change,
                decision: change === "unchanged" ? null : trace.decision,
                readonlyCount: sandbox.inputs_readonly.length,
                used: job.used, cached: job.cached,
            };
        });
        return { passed: issues.length === 0, issues, branches };
    }

    window.ExecutionBoundary = { check };
})();
