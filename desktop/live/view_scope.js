(function () {
    "use strict";

    const liveStatuses = new Set(["queued", "starting", "running", "unknown"]);

    function select(data, p) {
        const inProject = (items) => p === ""
            ? items.slice()
            : items.filter((item) => item.project_id === p);

        const tasks = inProject(data.tasks);
        const flows = inProject(data.flows);
        const jobs = inProject(data.jobs);
        const queue = inProject(data.queue);
        const allocations = inProject(data.allocations);
        const approvals = inProject(data.approvals);

        return {
            tasks,
            flows,
            jobs,
            queue,
            allocations,
            approvals,
            pending: approvals.filter((approval) => !approval.reply).length,
            waiting: queue.filter((entry) => entry.state === "waiting").length,
            live: jobs.filter((job) => liveStatuses.has(job.status)).length,
        };
    }

    window.ViewScope = { select };
}());
