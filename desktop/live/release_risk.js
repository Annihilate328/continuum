(function () {
    "use strict";

    function assess(input) {
        const { tests, reviewed, verified, backup, files } = input;
        let passed = 0;
        let failed = 0;
        let unmeasured = 0;
        let drifted = 0;
        let missing = 0;

        for (const { exit } of tests) {
            if (exit === 0) {
                passed += 1;
            } else if (Number.isInteger(exit)) {
                failed += 1;
            } else {
                unmeasured += 1;
            }
        }

        for (const { expected, current } of files) {
            if (expected == null || current == null) {
                missing += 1;
            } else if (expected !== current) {
                drifted += 1;
            }
        }

        const reasons = [];
        if (!reviewed) reasons.push("review");
        if (!verified) reasons.push("readback");
        if (failed > 0) reasons.push("failed");
        if (tests.length === 0 || unmeasured > 0) reasons.push("coverage");
        if (files.length === 0 || missing > 0) reasons.push("missing");
        if (drifted > 0) reasons.push("changed");
        if (!backup) reasons.push("backup");

        let level = "verified";
        if (!reviewed || !verified || failed > 0) {
            level = "blocked";
        } else if (reasons.length > 0) {
            level = "attention";
        }

        return { level, reasons, passed, failed, unmeasured, drifted, missing };
    }

    window.ReleaseRisk = { assess };
}());
