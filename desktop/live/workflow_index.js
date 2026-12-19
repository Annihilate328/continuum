(function () {
    "use strict";

    function compareUpdated(a, b) {
        if (a.updated === b.updated) return 0;
        if (a.updated === null) return 1;
        if (b.updated === null) return -1;
        return b.updated - a.updated;
    }

    function select(rows, filter) {
        const { project, query, scope, picked } = filter;
        const words = query.toLowerCase().match(/\S+/g) ?? [];
        const attention = [];
        const otherOpen = [];
        const closed = [];

        for (const row of rows) {
            if (project && row.project !== project) continue;
            if (words.length) {
                const fields = [row.title, row.task, row.project, ...row.agents]
                    .map(field => field.toLowerCase());
                if (!words.every(word => fields.some(field => field.includes(word)))) continue;
            }

            if (!row.open) {
                closed.push(row);
            } else if (row.attention) {
                attention.push(row);
            } else {
                otherOpen.push(row);
            }
        }

        const open = attention.length + otherOpen.length;
        const counts = {
            any: open + closed.length,
            open,
            closed: closed.length,
            attention: attention.length,
        };
        const groupsByScope = {
            any: [attention, otherOpen, closed],
            open: [attention, otherOpen],
            attention: [attention],
            closed: [closed],
        };
        const ids = groupsByScope[scope]
            .flatMap(group => group.sort(compareUpdated).map(row => row.id));
        const selected = picked !== "" && ids.includes(picked) ? picked : (ids[0] ?? null);

        return { ids, selected, counts };
    }

    window.WorkflowIndex = { select };
}());
