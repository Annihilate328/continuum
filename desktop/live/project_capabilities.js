(function () {
    "use strict";

    function describe({ active, read, development, held }) {
        const pauseReasons = [];
        if (!active) {
            pauseReasons.push("项目开关已关闭");
        }
        if (held) {
            pauseReasons.push("全局已暂停");
        }
        const pauseReason = pauseReasons.join("，");

        const readCapability = {
            id: "read",
            name: "只读检查",
            status: "已接入",
            detail: "下达只读检查前须确认。",
        };
        if (!read) {
            readCapability.status = "待开通";
            readCapability.detail = "请先申请项目访问权限，下达前仍须确认。";
        } else if (pauseReason) {
            readCapability.status = "已暂停";
            readCapability.detail = `${pauseReason}。恢复后下达前仍须确认。`;
        }

        const devCapability = {
            id: "dev",
            name: "隔离开发",
            status: "已有模板",
            detail: "每次下达前须确认允许修改的文件范围，模板不代表授权。",
        };
        if (!development) {
            devCapability.status = "待开通";
            devCapability.detail = "开通前须确认允许修改的文件。每次下达前须确认范围，模板不代表授权。";
        } else if (pauseReason) {
            devCapability.status = "已暂停";
            devCapability.detail = `${pauseReason}。恢复后每次下达前仍须确认范围，模板不代表授权。`;
        }

        return [
            {
                id: "record",
                name: "记录任务",
                status: "可记录",
                detail: "可随时记录任务，记录不会派发任务。",
            },
            readCapability,
            devCapability,
        ];
    }

    window.ProjectCapabilities = { describe };
})();
