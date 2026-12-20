(function () {
    'use strict';

    const fields = ['state', 'busy', 'unresolved', 'authorized'];

    function pick(v) {
        if (v === null || typeof v !== 'object' || Array.isArray(v) ||
            !fields.every((field) => Object.prototype.hasOwnProperty.call(v, field))) {
            return 'inspect';
        }

        const { state, busy, unresolved, authorized } = v;
        if (typeof busy !== 'boolean' || typeof unresolved !== 'boolean' ||
            typeof authorized !== 'boolean') {
            return 'inspect';
        }

        if (state !== 'current' && state !== 'behind' && state !== 'absent') {
            return 'inspect';
        }
        if (unresolved) {
            return 'reconcile';
        }
        if (state === 'current') {
            return 'none';
        }
        if (!authorized) {
            return 'manual';
        }
        if (busy) {
            return 'wait';
        }
        return 'backup';
    }

    window.RepairAdvice = { pick };
}());
