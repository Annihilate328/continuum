(function () {
    "use strict";

    const maxSteps = 12;
    const separators = /\r\n?|\n|[\u2028\u2029。;；→]|(然后|接着|接下来|最后|同时|并行)/u;
    const edgeSpaceAndCommas = /^[\s,，]+|[\s,，]+$/gu;
    const punctuationOnly = /^[\s\p{P}]*$/u;

    function classifyRole(title) {
        if (/验收|测试|验证|核对|复验/u.test(title)) return "验收";
        if (/规划|分析|调研|梳理/u.test(title)) return "规划";
        if (/发布|交付|集成/u.test(title)) return "交付";
        return "开发";
    }

    function parse(text) {
        const parts = text.split(separators);
        const steps = [];
        let connector;
        let currentGroup = [];
        let previousGroup = [];

        // Capturing only connector words leaves an undefined slot for punctuation separators.
        for (let index = 0; index < parts.length; index += 2) {
            const title = parts[index]
                .replace(edgeSpaceAndCommas, "")
                .replace(/^(?:首先|先)/u, "")
                .replace(edgeSpaceAndCommas, "");

            if (!punctuationOnly.test(title)) {
                if (steps.length === maxSteps) return { steps, overflow: true };

                if (connector !== "同时" && connector !== "并行") {
                    previousGroup = currentGroup;
                    currentGroup = [];
                }

                currentGroup.push(steps.length);
                steps.push({ title, depends: previousGroup.slice(), role: classifyRole(title) });
                connector = undefined;
            }

            connector = parts[index + 1] ?? connector;
        }

        return { steps, overflow: false };
    }

    window.GoalOutline = { parse };
}());
