(function () {
    'use strict';

    const modelNames = new Map([
        ['gpt-6.2-sol', 'GPT-6.2 Sol · High'],
        ['gpt-6.3-astra', 'GPT-6.3 Astra · High']
    ]);
    const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    const textFields = [
        ['title', '名称'],
        ['objective', '职责'],
        ['criterion', '验收标准']
    ];

    function escapeHtml(value) {
        return value.replace(/[&<>"']/g, character => entities[character]);
    }

    function branch(key) {
        return `分支 ${key.toUpperCase()}`;
    }

    function modelLabel(model) {
        return modelNames.get(model) ?? model;
    }

    function change(label, before, after, fold = false) {
        const oldValue = escapeHtml(before).replace(/\r\n?|\n/g, '<br>');
        const newValue = escapeHtml(after).replace(/\r\n?|\n/g, '<br>');
        if (fold && Math.max(before.length, after.length) > 120) {
            return `<li><details><summary>${label}</summary><p>原值 ${oldValue}</p>` +
                `<p>新值 ${newValue}</p></details></li>`;
        }
        return `<li><strong>${label}</strong> <span>原值 ${oldValue}</span> → <span>新值 ${newValue}</span></li>`;
    }

    function ownership(rows) {
        const owners = new Map();
        for (const row of rows) {
            for (const file of row.files) {
                owners.set(file, row.key);
            }
        }
        return owners;
    }

    function ownerLabel(key) {
        return key === undefined ? '未分配' : branch(key);
    }

    function personChanges(key, before, after) {
        const changes = [];
        const missing = '无此成员';
        for (const [field, label] of textFields) {
            const oldValue = before?.[field];
            const newValue = after?.[field];
            const oldText = oldValue?.trim() ? oldValue : '';
            const newText = newValue?.trim() ? newValue : '';
            const membershipChanged = field === 'title' && (!before || !after);
            if (membershipChanged || oldText !== newText) {
                changes.push(change(label, before ? oldText || '（空白）' : missing,
                    after ? newText || '（空白）' : missing, field !== 'title'));
            }
        }

        const oldDependencies = [...(before?.depends ?? [])].sort();
        const newDependencies = [...(after?.depends ?? [])].sort();
        if (oldDependencies.length !== newDependencies.length ||
            oldDependencies.some((dependency, index) => dependency !== newDependencies[index])) {
            const oldLabel = oldDependencies.map(branch).join('、');
            const newLabel = newDependencies.map(branch).join('、');
            changes.push(change('依赖', before ? oldLabel || '无依赖' : missing,
                after ? newLabel || '无依赖' : missing));
        }

        if (before?.model !== after?.model) {
            changes.push(change('执行模型', before ? modelLabel(before.model) : missing,
                after ? modelLabel(after.model) : missing));
        }

        if (!changes.length) {
            return '';
        }
        const action = !before ? ' · 新增' : !after ? ' · 移除' : '';
        return `<li><strong>${escapeHtml(branch(key))}${action}</strong><ul>${changes.join('')}</ul></li>`;
    }

    function render(original, current, originalReviewer, currentReviewer) {
        const changes = [];
        if (original.length !== current.length) {
            changes.push(change('执行人数', `${original.length} 人`, `${current.length} 人`));
        }

        const oldOwners = ownership(original);
        const newOwners = ownership(current);
        const files = [...new Set([...oldOwners.keys(), ...newOwners.keys()])].sort();
        for (const file of files) {
            const before = oldOwners.get(file);
            const after = newOwners.get(file);
            if (before !== after) {
                changes.push(change(`文件归属 <code>${escapeHtml(file)}</code>`, ownerLabel(before), ownerLabel(after)));
            }
        }

        const oldPeople = new Map(original.map(row => [row.key, row]));
        const newPeople = new Map(current.map(row => [row.key, row]));
        const keys = [...new Set([...oldPeople.keys(), ...newPeople.keys()])].sort();
        for (const key of keys) {
            const person = personChanges(key, oldPeople.get(key), newPeople.get(key));
            if (person) {
                changes.push(person);
            }
        }

        if (originalReviewer !== currentReviewer) {
            changes.push(change('独立验收模型', modelLabel(originalReviewer), modelLabel(currentReviewer)));
        }

        const content = changes.length ? `<ul>${changes.join('')}</ul>` : '<p>分工没有变化。</p>';
        return `<div class="team-diff">${content}</div>`;
    }

    window.TeamDiff = { render };
})();
