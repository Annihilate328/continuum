(function () {
    "use strict";

    /**
     * 返回按 seq 升序排列的步骤数组，每条队列记录保留一步。
     * seq 是原队号，request_id 仅供内部关联，node 是队列节点。
     * state、queued_at、admitted_at 是队列状态和两个原始 UTC 时间。
     * status 是唯一且节点相符的执行记录状态。used 是非缓存 token，
     * cached 是缓存 token。两项独立保留原值，null 表示缺少计量。
     * 无可确认关联时 status、used、cached 均为 null。
     * review_reason 为 null 时无需复核，本次关联异常值包括
     * missing_job（已放行缺回执）、ambiguous_request（关联不唯一）、
     * node_mismatch（执行记录与队列的节点不符）。
     * completed 仅表示执行记录已结束。failed 也可能发生在发送前。
     * 这些状态均不证明业务验收通过。
     */
    function build(activity) {
        const jobsByRequest = new Map();
        for (const job of activity.jobs) {
            const requestId = job.request_id;
            jobsByRequest.set(requestId, jobsByRequest.has(requestId) ? null : job);
        }

        const queueCounts = new Map();
        for (const {request_id} of activity.queue) {
            queueCounts.set(request_id, (queueCounts.get(request_id) ?? 0) + 1);
        }

        return activity.queue.map(({seq, request_id, node, state, queued_at, admitted_at}) => {
            const job = jobsByRequest.get(request_id);
            let reviewReason = null;

            if (job === null || (job && queueCounts.get(request_id) > 1)) {
                reviewReason = "ambiguous_request";
            } else if (!job && state === "admitted") {
                reviewReason = "missing_job";
            } else if (job && job.node !== node) {
                reviewReason = "node_mismatch";
            }

            const matchedJob = reviewReason === null ? job : null;
            return {
                seq,
                request_id,
                node,
                state,
                queued_at,
                admitted_at,
                status: matchedJob?.status ?? null,
                used: matchedJob?.used ?? null,
                cached: matchedJob?.cached ?? null,
                review_reason: reviewReason,
            };
        }).sort((left, right) => left.seq - right.seq);
    }

    window.RunSteps = {build};
}());
