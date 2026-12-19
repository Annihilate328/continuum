(function () {
    "use strict";

    const checks = new Map([
        [".py", "Python 编译"],
        [".js", "Node 语法"],
        [".cjs", "Node 语法"],
        [".css", "CSS 分隔符和引用"],
        [".md", "Markdown 文本"],
    ]);

    function suggest(paths, filter) {
        const words = filter.query.toLowerCase().match(/\S+/g) ?? [];
        const inputs = new Set(filter.inputs);
        const targets = new Set(filter.targets);
        const matches = [...new Set(paths)].filter((path) => {
            const lowerPath = path.toLowerCase();
            return words.every((word) => lowerPath.includes(word));
        });
        const groups = { target: [], input: [], candidate: [], reference: [] };

        for (const path of matches.sort()) {
            const extension = path.match(/\.[^./]+$/)?.[0];
            const check = checks.get(extension) ?? null;
            let group = check === null ? "reference" : "candidate";
            if (targets.has(path)) {
                group = "target";
            } else if (inputs.has(path)) {
                group = "input";
            }
            groups[group].push({ path, group, check });
        }

        return { matches: matches.length, items: Object.values(groups).flat().slice(0, 20) };
    }

    window.FileAdvice = { suggest };
})();
