(() => {
    "use strict";

    function build(tasks, links) {
        const ids = new Set(tasks.map(task => task.id));
        const parent = new Map();
        const type = new Map();
        const conflicts = new Set();

        function addEdge(child, from, edgeType) {
            if (child === from || !ids.has(child) || !ids.has(from) || conflicts.has(child)) {
                return;
            }
            if (!parent.has(child)) {
                parent.set(child, from);
                type.set(child, edgeType);
            } else if (parent.get(child) !== from) {
                conflicts.add(child);
                parent.delete(child);
                type.delete(child);
            }
        }

        // Register branch edges first so a matching execution edge keeps the branch type.
        for (const task of tasks) {
            addEdge(task.id, task.parent, "branch");
        }
        for (const link of links) {
            addEdge(link.execution, link.owner, "execution");
        }

        const visited = new Set();
        const cycleNodes = new Set();
        for (const id of ids) {
            const path = new Set();
            let current = id;
            while (parent.has(current) && !visited.has(current)) {
                visited.add(current);
                path.add(current);
                current = parent.get(current);
            }
            if (path.has(current)) {
                // The repeated node starts the cycle. Earlier nodes lead into it.
                const start = current;
                do {
                    cycleNodes.add(current);
                    current = parent.get(current);
                } while (current !== start);
            }
        }
        for (const id of cycleNodes) {
            parent.delete(id);
            type.delete(id);
        }

        const roots = [];
        const owner = new Map();
        const members = new Map();
        for (const id of ids) {
            members.set(id, [id]);
        }
        for (const id of ids) {
            if (!parent.has(id)) {
                roots.push(id);
                type.set(id, "root");
            }
            let current = id;
            while (parent.has(current)) {
                current = parent.get(current);
                members.get(current).push(id);
            }
            owner.set(id, current);
        }

        return { roots, parent, owner, members, type };
    }

    window.TaskLinks = { build };
})();
