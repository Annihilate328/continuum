(function () {
    "use strict";

    function normalize(value) {
        return value.normalize("NFKC")
            .replace(/[A-Z]/g, (letter) => letter.toLowerCase())
            .replace(/\s+/g, " ")
            .trim();
    }

    function matches(text, fields) {
        if (typeof text !== "string" || !Array.isArray(fields)) {
            return false;
        }

        const query = normalize(text);
        if (query === "") {
            return true;
        }

        const searchableFields = [];
        for (let index = 0; index < fields.length; index += 1) {
            if (!Object.prototype.hasOwnProperty.call(fields, index)) {
                continue;
            }
            const field = fields[index];
            if (typeof field === "string") {
                searchableFields.push(normalize(field));
            }
        }

        return query.split(" ").every((word) =>
            searchableFields.some((field) => field.includes(word))
        );
    }

    window.WorkSearch = { matches };
}());
