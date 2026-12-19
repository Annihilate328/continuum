(function () {
    "use strict";

    function describeResumption(record, stepsByNumber, completedRequests) {
        const issues = [...record.issues];
        if (record.verified) {
            const unmatchedNumbers = [];
            for (const {seq, node, request_id} of record.queue) {
                const step = stepsByNumber.get(seq);
                if (!step || step.node !== node || step.request_id !== request_id) {
                    unmatchedNumbers.push(seq);
                }
            }
            if (unmatchedNumbers.length > 0) {
                unmatchedNumbers.sort((left, right) => left - right);
                issues.push(`队号 ${unmatchedNumbers.join("、")} 的接回记录无法与当前步骤唯一对应。`);
            }
            if (record.completed.some((requestId) => !completedRequests.has(requestId))) {
                issues.push("有保留请求缺少已结束回合的证据。");
            }
        }

        const verified = record.verified && issues.length === 0;
        return {
            event: record.event,
            checkpoint: record.checkpoint,
            at: record.at,
            queue_numbers: record.queue.map(({seq}) => seq).sort((left, right) => left - right),
            retained_count: verified ? record.completed.length : null,
            verified,
            message: verified ? "已安全接续。" : "接续待核对。",
            issues,
        };
    }

    /**
     * D 接收 {steps, resumptions, no_resumption_message}。
     * steps 按原队号排列，state 是队列状态（waiting、admitted、cancelled）。
     * status 是 A 的回合状态（queued、starting、running、unknown、completed、
     * failed 或 null）。completed 表示回合结束，业务验收需另有证据。
     * review_reason 为 null 或 missing_job（缺回执）、ambiguous_request
     * （关联不唯一）、node_mismatch（节点不符）。
     * used 是非缓存 token，cached 是缓存 token，两项的 null 均表示缺少计量。
     * resumptions 按接续事件排列，event 和 checkpoint 分别是接续及保存
     * 事件编号，at 是接续时间，queue_numbers 是记录中的原队号。
     * verified 表示安全接续，retained_count 是已核实的保留回合数，
     * 待核对时为 null。message 和 issues 是中文展示文案。
     * resumptions 为空时使用 no_resumption_message，步骤仍完整展示。
     */
    function combine(steps, history) {
        const stepsByNumber = new Map();
        const completedRequests = new Set();
        for (const step of steps) {
            const {seq, request_id, status, review_reason} = step;
            stepsByNumber.set(seq, stepsByNumber.has(seq) ? null : step);
            // failed 可能发生于发送前。completed 才能确认回合已结束。
            if (status === "completed" && review_reason === null) {
                completedRequests.add(request_id);
            }
        }

        const resumptions = history.resumptions.map((record) =>
            describeResumption(record, stepsByNumber, completedRequests)
        );
        return {
            steps: steps.map(({seq, node, state, status, used, cached, review_reason}) =>
                ({seq, node, state, status, used, cached, review_reason})
            ).sort((left, right) => left.seq - right.seq),
            resumptions,
            no_resumption_message: resumptions.length === 0 ? "尚无接续记录。" : null,
        };
    }

    window.RunStatus = {combine};
}());
