(function () {
    "use strict";

    const testPath = /^desktop\/live\/tests\/[A-Za-z0-9_-]+\.(cjs|js|py)$/;
    const sourcePath = /^desktop\/live\/[A-Za-z0-9_-]+\.(py|js|css|html)$/;

    function label(key, files, testFile) {
        if (key === "plan") return "规划";
        if (key === "review") return "独立验收";
        if (typeof key !== "string" || !/^[a-d]$/.test(key)) return "";

        const suffix = key.toUpperCase();
        if (!Array.isArray(files) || files.length === 0) return "分支 " + suffix;

        if (files.length === 1 && typeof testFile === "string" && testPath.test(testFile) &&
            Object.getOwnPropertyDescriptor(files, 0)?.value === testFile) {
            return "测试 " + suffix;
        }

        for (let index = 0; index < files.length; index += 1) {
            const file = Object.getOwnPropertyDescriptor(files, index)?.value;
            if (typeof file !== "string" || !sourcePath.test(file)) return "分支 " + suffix;
        }
        return "开发 " + suffix;
    }

    window.WorkRole = { label };
})();
