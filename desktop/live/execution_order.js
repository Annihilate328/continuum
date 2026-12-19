(() => {
    "use strict";

    /*
     * check 返回 { passed, issues, peak, limit, pairs, branches }。
     * passed 表示全部核对项通过，issues 是中文纯文本数组。
     * peak 是回执区间的峰值人数，limit 是本任务并行上限。
     * pairs 按分工顺序逐对列出 { left, right, hostSeconds }，left 和 right
     * 是分支编号，hostSeconds 是两种区间均正重合时的宿主重合秒数。
     * branches 按分工顺序列出 { key, depends }，含分支编号和直接前置编号数组。
     */
    function check(trace) {
        const limit = trace.parallel;
        const issues = [];
        const endByKey = new Map(trace.branches.map(({ key, job }) => [key, job.receipts.finished.at]));
        const intervals = trace.branches.map(({ key, depends, queue, job, handoff }) => {
            const { queued_at: queuedAt, admitted_at: admittedAt } = queue;
            const { started, finished } = job.receipts;
            const branch = `分支 ${key.toUpperCase()}`;
            if (queue.state !== "admitted") {
                issues.push(`${branch}的队列未放行`);
            }
            if (job.status !== "completed") {
                issues.push(`${branch}的回合未完成`);
            }
            if (finished.outcome !== "completed") {
                issues.push(`${branch}的结束回执未确认完成`);
            }
            if (finished.process_closed !== true) {
                issues.push(`${branch}的结束回执未确认进程关闭`);
            }
            if (queuedAt > admittedAt) {
                issues.push(`${branch}的入队晚于放行`);
            }
            if (admittedAt > started.at) {
                issues.push(`${branch}的放行晚于开始回执`);
            }
            if (started.at > finished.at) {
                issues.push(`${branch}的开始回执晚于结束回执`);
            }
            if (started.host_start > finished.host_end) {
                issues.push(`${branch}的宿主开始晚于宿主结束`);
            }

            if (depends.length > 0) {
                if (!handoff) {
                    issues.push(`${branch}缺少交接记录`);
                } else {
                    if (handoff.at > queuedAt) {
                        issues.push(`${branch}的交接晚于入队`);
                    }
                    for (const upstream of depends) {
                        const upstreamEnd = endByKey.get(upstream);
                        const upstreamLabel = `分支 ${upstream.toUpperCase()}`;
                        if (upstreamEnd === undefined) {
                            issues.push(`${upstreamLabel}缺少供${branch}核对的上游结束回执`);
                        } else if (upstreamEnd > handoff.at) {
                            issues.push(`${upstreamLabel}的结束回执晚于${branch}的交接`);
                        }
                    }
                }
            }

            return { key, start: started.at, end: finished.at, hostStart: started.host_start, hostEnd: finished.host_end };
        });

        // 峰值只会在正长度区间的起点增加。固定格式的 UTC 字符串按字典序保留微秒。
        const activeIntervals = intervals.filter(({ start, end }) => start < end);
        const peak = Math.max(0, ...activeIntervals.map(({ start }) =>
            activeIntervals.filter(interval => interval.start <= start && start < interval.end).length));
        if (peak > limit) {
            issues.push(`回执区间的峰值人数 ${peak} 超过并行上限 ${limit}`);
        }

        const pairs = [];
        for (const [index, left] of activeIntervals.entries()) {
            for (const right of activeIntervals.slice(index + 1)) {
                const hostSeconds = Math.min(left.hostEnd, right.hostEnd) - Math.max(left.hostStart, right.hostStart);
                if (hostSeconds > 0 && left.start < right.end && right.start < left.end) {
                    pairs.push({ left: left.key, right: right.key, hostSeconds });
                }
            }
        }

        const branches = trace.branches.map(({ key, depends }) => ({ key, depends: [...depends] }));
        return { passed: issues.length === 0, issues, peak, limit, pairs, branches };
    }

    window.ExecutionOrder = { check };
})();
