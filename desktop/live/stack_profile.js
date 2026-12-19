(function () {
  "use strict";

  const rules = [
    {
      name: "Python",
      extensions: [".py"],
      filenames: ["pyproject.toml", "requirements.txt"],
      check: { name: "Python 编译", extensions: [".py"] },
    },
    {
      name: "JavaScript",
      extensions: [".js", ".cjs", ".mjs"],
      filenames: ["package.json"],
      check: { name: "Node 语法", extensions: [".js", ".cjs"] },
    },
    {
      name: "TypeScript",
      extensions: [".ts", ".tsx"],
      filenames: ["tsconfig.json"],
    },
    {
      name: "页面与样式",
      extensions: [".html", ".css"],
      check: { name: "CSS 分隔符和引用", extensions: [".css"] },
    },
    {
      name: "Markdown",
      extensions: [".md"],
      check: { name: "Markdown 文本", extensions: [".md"] },
    },
  ];

  function describe(paths) {
    const uniquePaths = new Set(paths);
    const counts = rules.map(() => 0);
    const applicableChecks = new Set();

    for (const path of uniquePaths) {
      const filename = path.slice(path.lastIndexOf("/") + 1);
      const dot = filename.lastIndexOf(".");
      const extension = dot === -1 ? "" : filename.slice(dot);
      const index = rules.findIndex((rule) =>
        rule.extensions.includes(extension) || rule.filenames?.includes(filename)
      );

      if (index === -1) continue;
      counts[index] += 1;
      const { check } = rules[index];
      if (check?.extensions.includes(extension)) applicableChecks.add(check.name);
    }

    const stacks = [];
    const checks = [];
    for (const [index, { name, check }] of rules.entries()) {
      const count = counts[index];
      if (count > 0) stacks.push({ name, count });
      if (check && applicableChecks.has(check.name)) checks.push(check.name);
    }

    return { total: uniquePaths.size, stacks, checks };
  }

  window.StackProfile = { describe };
})();
