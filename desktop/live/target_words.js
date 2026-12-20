(function () {
    'use strict';

    function trimText(value) {
        return typeof value === 'string' ? value.trim() : '';
    }

    window.TargetWords = {
        context(viewName, targetName, different) {
            const target = trimText(targetName);
            if (!target) {
                return '先选择下达项目';
            }
            if (different === true) {
                const view = trimText(viewName) || '全部项目';
                return `正在查看 ${view}，新任务将发给 ${target}。`;
            }
            return `下达给 ${target}`;
        },

        confirm(targetName, root) {
            const target = trimText(targetName);
            const path = trimText(root);
            return target && path ? `本次下达给 ${target} · ${path}` : '';
        },
    };
}());
