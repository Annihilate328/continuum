(function () {
    "use strict";

    const statusPriority = {
        changed: 0,
        pending: 1,
        failed: 2,
        sending: 3,
        included: 4,
        verified: 5,
    };

    function group(rows) {
        const groups = new Map();

        for (const { id, key, ref, sha, status } of rows) {
            const target = JSON.stringify([key, ref, sha]);
            const entry = groups.get(target);
            if (!entry) {
                groups.set(target, { head: id, ids: [id], priority: statusPriority[status] });
                continue;
            }

            entry.ids.push(id);
            if (id > entry.head) {
                entry.head = id;
                entry.priority = statusPriority[status];
            }
        }

        return Array.from(groups.values())
            .sort((a, b) => a.priority - b.priority || b.head - a.head)
            .map(({ head, ids }) => ({ head, ids: ids.sort((a, b) => b - a) }));
    }

    window.PushBoard = { group };
}());
