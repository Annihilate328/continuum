(function () {
    "use strict";

    function find(titles, query, limit) {
        if (!Array.isArray(titles) || typeof query !== "string" ||
            !Number.isInteger(limit) || limit < 1 || limit > 20) {
            return [];
        }

        const normalizedQuery = query.toLowerCase().trim();
        const words = normalizedQuery ? normalizedQuery.split(/\s+/) : [];
        const matches = [];

        for (let index = 0; index < titles.length && matches.length < limit; index++) {
            const title = titles[index];
            if (typeof title !== "string" || !title.trim()) {
                continue;
            }

            const normalizedTitle = title.toLowerCase();
            if (words.every((word) => normalizedTitle.includes(word))) {
                matches.push(index);
            }
        }

        return matches;
    }

    window.ResultLookup = { find };
})();
