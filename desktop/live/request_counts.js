(function () {
    "use strict";

    function count(rows) {
        const counts = {
            requests: rows.length,
            turns: 0,
            notStarted: 0,
            unconfirmed: 0,
            complete: 0,
            missing: 0,
        };

        for (const { hasTurn, failed, final } of rows) {
            if (hasTurn) {
                counts.turns += 1;
                if (final) {
                    counts.complete += 1;
                } else {
                    counts.missing += 1;
                }
            } else if (failed) {
                counts.notStarted += 1;
            } else {
                counts.unconfirmed += 1;
            }
        }

        return counts;
    }

    window.RequestCounts = { count };
}());
