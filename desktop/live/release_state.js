(function () {
    "use strict";

    const objectConstructorSource = Function.prototype.toString.call(Object);

    function ownValue(object, name) {
        const descriptor = Object.getOwnPropertyDescriptor(object, name);
        return descriptor && Object.hasOwn(descriptor, "value") ? descriptor.value : undefined;
    }

    function isPlainObject(value) {
        if (value === null || typeof value !== "object" || Array.isArray(value)) {
            return false;
        }

        const prototype = Object.getPrototypeOf(value);
        if (prototype === null || prototype === Object.prototype) {
            return true;
        }

        // Recognize Object.prototype from another JavaScript realm.
        const constructor = ownValue(prototype, "constructor");
        return typeof constructor === "function" &&
            Function.prototype.toString.call(constructor) === objectConstructorSource &&
            ownValue(constructor, "prototype") === prototype;
    }

    function isDigest(value) {
        return typeof value === "string" && value.length === 64 && !/[^0-9a-f]/.test(value);
    }

    function describe(value) {
        let preview;
        let saved;
        let independent;
        try {
            if (!isPlainObject(value)) {
                return "unavailable";
            }
            preview = ownValue(value, "preview");
            saved = ownValue(value, "saved");
            independent = ownValue(value, "independent");
        } catch {
            return "unavailable";
        }

        if (!isDigest(preview) ||
            (saved !== null && !isDigest(saved)) ||
            (independent !== null && !isDigest(independent))) {
            return "unavailable";
        }

        if (saved === null) {
            return "ready";
        }
        if (saved !== preview) {
            return "conflict";
        }
        if (independent === preview) {
            return "verified";
        }
        if (independent === null) {
            return "built";
        }
        return "stale";
    }

    window.ReleaseState = { describe };
})();
