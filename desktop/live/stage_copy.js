(function () {
  "use strict";

  window.StageCopy = {
    text(rank, peers, dependencies) {
      if (!Number.isInteger(rank) || rank < 1 || rank > 6 ||
          !Number.isInteger(peers) || peers < 1 || peers > 6 ||
          !Array.isArray(dependencies) || dependencies.length > 5) {
        return null;
      }

      const names = [];
      const count = dependencies.length;
      for (let index = 0; index < count; index += 1) {
        if (!Object.prototype.hasOwnProperty.call(dependencies, index)) {
          return null;
        }

        const dependency = dependencies[index];
        if (typeof dependency !== "string") {
          return null;
        }

        const name = dependency.trim();
        if (name === "" || names.includes(name)) {
          return null;
        }
        names.push(name);
      }

      return {
        stage: `第 ${rank} 步${peers > 1 ? " · 可并行" : ""}`,
        needs: names.length === 0 ? "起点" : `依赖 ${names.join("、")}`,
      };
    },
  };
})();
