(function () {
    "use strict";

    function group(rows, field) {
        const groups = new Map();

        for (const row of rows) {
            const key = row[field];
            let summary = groups.get(key);
            if (summary === undefined) {
                summary = {
                    key,
                    total: 0,
                    complete: 0,
                    partial: 0,
                    missing: 0,
                    input: null,
                    output: null,
                    cached: null,
                    used: null,
                };
                groups.set(key, summary);
            }

            summary.total += 1;
            const { cost } = row;
            if (cost === undefined || cost === null) {
                summary.missing += 1;
                continue;
            }

            if (cost.partial) {
                summary.partial += 1;
            } else {
                summary.complete += 1;
            }
            summary.input = (summary.input ?? 0) + cost.input;
            summary.output = (summary.output ?? 0) + cost.output;
            summary.cached = (summary.cached ?? 0) + cost.cached;
            summary.used = summary.input + summary.output;
        }

        return Array.from(groups.values());
    }

    window.SpendRollup = { group };
}());
