(function () {
    "use strict";

    const kindOrder = {
        permission: 1,
        blocked: 2,
        revision: 3,
        receipt: 4,
        review: 5,
        plan: 6,
        close: 7,
    };

    function rank(rows) {
        const entries = rows.map(({ key, kind, remaining, state }, index) => {
            const isUrgent = kind === "permission" &&
                (state === "waiting" || state === "presenting") && remaining > 0;

            return {
                key,
                priority: isUrgent ? 0 : kindOrder[kind],
                seconds: isUrgent ? remaining : 0,
                index,
            };
        });

        entries.sort((a, b) =>
            a.priority - b.priority || a.seconds - b.seconds || a.index - b.index
        );
        return entries.map(({ key }) => key);
    }

    window.ActionOrder = { rank };
}());
