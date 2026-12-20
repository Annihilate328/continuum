(function () {
    "use strict";

    function describe(rows, slots) {
        const waves = [];
        const placed = new Set();
        let remaining = rows;

        while (remaining.length > 0) {
            const wave = remaining.filter(row => row.depends.every(key => placed.has(key)));
            waves.push(wave);
            for (const row of wave) {
                placed.add(row.key);
            }
            remaining = remaining.filter(row => !placed.has(row.key));
        }

        const metrics = new Map(rows.map(row => [row.key, {
            downstream: new Set(),
            pathLength: 1,
        }]));

        // Each branch already knows its downstream branches when it updates its parents.
        for (let index = waves.length - 1; index >= 0; index -= 1) {
            for (const row of waves[index]) {
                const branch = metrics.get(row.key);
                for (const key of row.depends) {
                    const parent = metrics.get(key);
                    parent.downstream.add(row.key);
                    for (const descendant of branch.downstream) {
                        parent.downstream.add(descendant);
                    }
                    parent.pathLength = Math.max(parent.pathLength, branch.pathLength + 1);
                }
            }
        }

        const ranked = waves[0].slice().sort((left, right) => {
            const first = metrics.get(left.key);
            const second = metrics.get(right.key);
            return second.pathLength - first.pathLength
                || second.downstream.size - first.downstream.size
                || right.files.length - left.files.length;
        }).map(row => row.key);

        return {
            waves: waves.map(wave => wave.map(row => row.key)),
            front: ranked.slice(0, slots),
            waiting: ranked.slice(slots),
            impact: Object.fromEntries(rows.map(row => [row.key, metrics.get(row.key).downstream.size])),
            files: rows.reduce((total, row) => total + row.files.length, 0),
            depth: waves.length,
        };
    }

    window.TeamPacing = { describe };
})();
