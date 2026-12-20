(function () {
    "use strict";

    function trail(integration, checked, approved, released, version) {
        const numbers = [integration, checked, approved, released];
        if (version !== undefined) {
            numbers.push(version);
        }

        const valid = numbers.every((number, index) =>
            Number.isSafeInteger(number) && number > 0 &&
            (index === 0 || number > numbers[index - 1])
        );
        if (!valid) {
            return "";
        }

        const labels = ["分支集成", "整版检查", "主控验收", "本机交付", "版本"];
        return numbers.map((number, index) => `${labels[index]} #${number}`).join(" · ");
    }

    window.ResultProof = { trail };
})();
