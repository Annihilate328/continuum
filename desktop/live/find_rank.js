(function () {
    "use strict";

    function normalize(text) {
        return text.normalize("NFKC").toLowerCase().replace(/[\s\u0085]+/g, " ").trim();
    }

    function rank(row, query, words) {
        const aliases = row.aliases.map(normalize);
        const title = normalize(row.title);

        if (aliases.includes(query)) return 0;
        if (title === query) return 1;
        if (aliases.some(alias => alias.startsWith(query))) return 2;
        if (title.startsWith(query)) return 3;
        if (title.includes(query) || aliases.some(alias => alias.includes(query))) return 4;

        const fields = [title, ...aliases, ...row.extra.map(normalize)];
        return words.every(word => fields.some(field => field.includes(word))) ? 5 : -1;
    }

    function search(rows, query) {
        const normalizedQuery = normalize(query);
        if (!normalizedQuery) {
            return rows.map(row => row.key);
        }

        const words = normalizedQuery.split(" ");
        const matches = [[], [], [], [], [], []];
        for (const row of rows) {
            const priority = rank(row, normalizedQuery, words);
            if (priority !== -1) {
                matches[priority].push(row.key);
            }
        }
        return matches.flat();
    }

    window.FindRank = { search };
})();
