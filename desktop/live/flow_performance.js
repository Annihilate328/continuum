(function () {
    'use strict';

    function compute(rows) {
        const summary = {
            total: rows.length,
            accepted: 0,
            stopped: 0,
            open: 0,
            reviewed: 0,
            integrated: 0,
            reworked: 0,
            extra: 0,
            timed: 0,
            median: null,
            p95: null,
        };
        const durations = [];

        for (const { status, duration, rework, extra, reviewed, integrated } of rows) {
            summary[status] += 1;
            summary.extra += extra;
            if (reviewed) {
                summary.reviewed += 1;
            }
            if (integrated) {
                summary.integrated += 1;
            }

            if (status !== 'accepted') {
                continue;
            }
            if (rework) {
                summary.reworked += 1;
            }
            if (Number.isInteger(duration) && duration >= 0) {
                durations.push(duration);
            }
        }

        summary.timed = durations.length;
        if (summary.timed > 0) {
            durations.sort((left, right) => left - right);
            summary.median = durations[Math.ceil(summary.timed * 0.5) - 1];
            summary.p95 = durations[Math.ceil(summary.timed * 0.95) - 1];
        }

        return summary;
    }

    window.FlowPerformance = { compute };
})();
