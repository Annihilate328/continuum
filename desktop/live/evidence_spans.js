(function () {
    'use strict';

    const blockedNeighbor = /[A-Za-z0-9_/#]/;

    function read(text, allowed) {
        const allowedIds = new Set(allowed);
        const spans = [];

        for (const match of text.matchAll(/#([1-9][0-9]*)/g)) {
            const start = match.index;
            const end = start + match[0].length;
            if (blockedNeighbor.test(text.charAt(start - 1)) ||
                blockedNeighbor.test(text.charAt(end))) {
                continue;
            }

            const id = Number(match[1]);
            if (allowedIds.has(id)) {
                spans.push({ start, end, id });
            }
        }

        return spans;
    }

    window.EvidenceSpans = { read };
}());
