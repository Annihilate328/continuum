(function () {
    "use strict";

    function allocate(rows, limit) {
        const used = rows.reduce((total, row) => total + row.busy, 0);
        const free = Math.max(0, limit - used);
        const over = Math.max(0, used - limit);
        const picks = [];
        if (free === 0) {
            return { used, free, over, picks };
        }

        const projects = rows.map(({ id, busy, ready }) => ({ id, busy, ready, next: 0 }));
        while (picks.length < free) {
            let bestProject;
            let bestCandidate;
            let bestLoad;

            for (const project of projects) {
                const candidate = project.ready[project.next];
                if (!candidate) {
                    continue;
                }

                const load = project.busy + project.next;
                if (
                    !bestCandidate ||
                    candidate.effective > bestCandidate.effective ||
                    (candidate.effective === bestCandidate.effective &&
                        (load < bestLoad || (load === bestLoad && candidate.seq < bestCandidate.seq)))
                ) {
                    bestProject = project;
                    bestCandidate = candidate;
                    bestLoad = load;
                }
            }

            if (!bestProject) {
                break;
            }
            picks.push({ id: bestProject.id, seq: bestCandidate.seq });
            bestProject.next += 1;
        }

        return { used, free, over, picks };
    }

    window.SeatPressure = { allocate };
}());
