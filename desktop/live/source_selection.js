(function () {
    "use strict";

    function plan(paths, rows) {
        const matchesByPath = new Map();
        for (const path of paths) {
            matchesByPath.set(path, { count: 0, selectable: false, isOriginal: false });
        }

        const result = { ready: [], blocked: [], unchanged: [], outside: 0 };
        for (const { path, selectable, original } of rows) {
            const current = matchesByPath.get(path);
            const previous = original ? matchesByPath.get(original) : undefined;

            if (current) {
                current.count += 1;
                current.selectable = selectable === true && !original;
            }
            if (previous) {
                previous.isOriginal = true;
            }
            if (!current && !previous) {
                result.outside += 1;
            }
        }

        for (const [path, match] of matchesByPath) {
            if (match.count === 0 && !match.isOriginal) {
                result.unchanged.push(path);
            } else if (match.count === 1 && match.selectable && !match.isOriginal) {
                result.ready.push(path);
            } else {
                result.blocked.push(path);
            }
        }

        return result;
    }

    window.SourceSelection = { plan };
})();
