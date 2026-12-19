(function () {
    "use strict";

    function build(nodes) {
        const byKey = new Map();
        let ready = [];

        for (const { key, depends } of nodes) {
            const dependencies = new Set(depends);
            const entry = { dependencies, remaining: dependencies.size, dependents: [], layer: -1 };
            byKey.set(key, entry);
            if (entry.remaining === 0) ready.push(entry);
        }

        for (const entry of byKey.values()) {
            for (const from of entry.dependencies) {
                byKey.get(from)?.dependents.push(entry);
            }
        }

        const layers = [];
        while (ready.length > 0) {
            const layer = layers.length;
            layers.push([]);
            const next = [];

            for (const entry of ready) {
                entry.layer = layer;
                for (const dependent of entry.dependents) {
                    dependent.remaining -= 1;
                    if (dependent.remaining === 0) next.push(dependent);
                }
            }

            ready = next;
        }

        const edges = [];
        const unresolved = [];
        // 按输入顺序填充各层和连线，避免前置节点的处理顺序影响输出。
        for (const [key, entry] of byKey) {
            if (entry.layer === -1) {
                unresolved.push(key);
                continue;
            }

            layers[entry.layer].push(key);
            for (const from of entry.dependencies) {
                edges.push({ from, to: key });
            }
        }

        return { layers, edges, unresolved };
    }

    window.WorkflowEdges = { build };
})();
