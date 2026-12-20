(function () {
    "use strict";

    const advice = new Map([
        ["python", [
            "Python 版本符合 3.11 或更高的要求",
            "请确认已安装 Python 3.11 或更高版本",
        ]],
        ["sqlite", [
            "SQLite 数据库引擎可用",
            "SQLite 引擎未通过检查，请确认 Python 支持 SQLite",
        ]],
        ["web", [
            "已找到管理台界面文件",
            "界面文件未通过检查，请将安装包完整解压到单独目录",
        ]],
        ["database", [
            "项目记录库通过检查",
            "项目记录库未通过检查，请先保留原件，再打开本机维护查看",
        ]],
        ["git", [
            "Git 可用于管理本地版本",
            "未确认 Git 可用，仍可建项",
        ]],
        ["node", [
            "Node.js 可用于自动语法检查",
            "未确认 Node.js 可用，自动语法检查暂不可用",
        ]],
        ["codex", [
            "已找到 Codex 执行程序，登录和执行权限需另行确认",
            "未确认能找到 Codex 执行程序，请检查安装位置",
        ]],
        ["host", [
            "项目授权入口已配置，登录和执行权限需另行确认",
            "项目授权入口未确认配置，仍可登记项目",
        ]],
    ]);

    window.SetupAdvice = {
        describe(id, status) {
            const messages = advice.get(id);
            if (!messages) {
                return "请打开本机维护查看";
            }

            const [passed, needsAttention] = messages;
            return status === "ok" ? passed : needsAttention;
        },
    };
})();
