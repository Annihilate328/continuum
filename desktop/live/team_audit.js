(() => {
  "use strict";

  const supportedModels = new Set(["gpt-6.2-sol", "gpt-6.3-astra"]);
  // 与 team_rules.py 的 str.strip() 使用相同的空白字符范围。
  const titleEdgeWhitespace = /^[\p{White_Space}\u001c-\u001f]|[\p{White_Space}\u001c-\u001f]$/u;

  function isTitle(value) {
    return typeof value === "string" && value.length > 0 && Array.from(value).length <= 60 &&
      !titleEdgeWhitespace.test(value) && !value.includes("\0");
  }

  function isPath(path) {
    return typeof path === "string" && path.trim().length > 0 &&
      !/[^\x01-\x7f]/.test(path) && !/^(?:[\\/]|[a-z][a-z0-9+.-]*:)/i.test(path.trimStart());
  }

  function isDigest(value) {
    return typeof value === "string" && value.length === 64 && /^[0-9a-f]+$/.test(value);
  }

  function readList(value, label, issues) {
    if (Array.isArray(value)) return value;
    issues.push(`${label}缺失或格式无效`);
    return [];
  }

  function indexRecords(value, field, expected, label, issues) {
    const records = new Map();
    const list = readList(value, label, issues);
    for (const [position, record] of list.entries()) {
      const key = record?.[field];
      if (!expected.has(key)) {
        issues.push(`${label}第 ${position + 1} 项无有效对应记录`);
      } else if (records.has(key)) {
        issues.push(`${label}重复覆盖${expected.get(key)}`);
      } else {
        records.set(key, record);
      }
    }
    for (const [key, description] of expected) {
      if (!records.has(key)) issues.push(`${label}缺少${description}`);
    }
    return records;
  }

  function checkDependencies(dependencies, issues) {
    const pending = new Map(dependencies);
    const completed = new Set();
    while (pending.size > 0) {
      const ready = Array.from(pending).filter(([, depends]) =>
        depends.every((key) => completed.has(key)));
      if (ready.length === 0) {
        issues.push("执行者的前置依赖存在环");
        return;
      }
      for (const [key] of ready) {
        pending.delete(key);
        completed.add(key);
      }
    }
  }

  function check(manifest) {
    const issues = [];
    const rows = manifest?.rows;
    if (!Array.isArray(rows) || rows.length < 1 || rows.length > 4) {
      return { passed: false, issues: ["分工须包含 1 至 4 名执行者"] };
    }

    const branches = new Map(Array.from("abcd".slice(0, rows.length), (key) =>
      [key, `执行者 ${key.toUpperCase()}`]));
    const dependencies = new Map();
    const assignments = [];
    for (const [position, [branch, label]] of Array.from(branches).entries()) {
      const row = rows[position];
      if (row?.key !== branch) issues.push(`第 ${position + 1} 行的编号应为 ${branch.toUpperCase()}`);
      if (!isTitle(row?.title)) issues.push(`${label}的名称格式无效，须为 1 至 60 字且首尾无空白`);
      if (!supportedModels.has(row?.model)) issues.push(`${label}的模型缺失或不受支持`);

      const depends = row?.depends;
      if (!Array.isArray(depends) || new Set(depends).size !== depends.length ||
          Array.from(depends).some((key) => key === branch || !branches.has(key))) {
        issues.push(`${label}的前置依赖无效`);
      } else {
        dependencies.set(branch, depends);
      }

      const files = row?.files;
      if (!Array.isArray(files) || files.length < 1 || files.length > 4) {
        issues.push(`${label}须分配 1 至 4 个文件`);
      } else {
        for (const path of files) assignments.push({ branch, path });
      }
    }
    if (dependencies.size === branches.size) checkDependencies(dependencies, issues);

    const authorized = new Map();
    const authorizedNames = new Set();
    const authorization = readList(manifest.authorized, "授权清单", issues);
    if (authorization.length < 1 || authorization.length > 8) {
      issues.push("授权清单须包含 1 至 8 个文件");
    }
    for (const [position, file] of authorization.entries()) {
      const label = `授权文件第 ${position + 1} 项`;
      if (!isPath(file?.path) || (file.pool !== "a" && file.pool !== "b")) {
        issues.push(`${label}的路径或分组无效`);
        continue;
      }
      // 路径通过 ASCII 校验后，小写转换与 Python casefold 的去重结果一致。
      const foldedPath = file.path.toLowerCase();
      if (authorizedNames.has(foldedPath)) {
        issues.push(`${label}的路径重复`);
      } else {
        authorizedNames.add(foldedPath);
        authorized.set(file.path, label);
      }
    }
    const owners = indexRecords(assignments, "path", authorized, "分工记录", issues);

    const reviews = indexRecords(manifest.reviews, "branch", branches, "独立验收", issues);
    for (const [branch, review] of reviews) {
      if (review.verdict !== "pass") issues.push(`${branches.get(branch)}的独立验收未通过`);
    }

    const changes = indexRecords(manifest.changes, "branch", branches, "改动分组", issues);
    const changedFiles = [];
    for (const [branch, group] of changes) {
      const files = readList(group.files, `${branches.get(branch)}的改动文件`, issues);
      for (const file of files) changedFiles.push({ branch, path: file?.path, after: file?.after });
    }
    const changed = indexRecords(changedFiles, "path", authorized, "改动记录", issues);
    const checks = indexRecords(manifest.checks, "path", authorized, "预设检查", issues);
    const written = indexRecords(manifest.written, "path", authorized, "写回记录", issues);
    for (const [path, label] of authorized) {
      const owner = owners.get(path);
      const change = changed.get(path);
      const preset = checks.get(path);
      const writeback = written.get(path);
      if (owner && change && change.branch !== owner.branch) issues.push(`${label}的改动归属错误`);
      if (owner && preset && preset.branch !== owner.branch) issues.push(`${label}的检查归属错误`);
      if (preset && (typeof preset.check !== "string" || preset.check.trim() === "")) {
        issues.push(`${label}的检查类型缺失或无效`);
      }

      const versions = [
        [change, change?.after, "改动"],
        [preset, preset?.sha256, "检查"],
        [writeback, writeback?.after, "写回"],
      ];
      for (const [record, digest, source] of versions) {
        if (record && !isDigest(digest)) issues.push(`${label}的${source}摘要格式无效`);
      }
      if (versions.every(([, digest]) => isDigest(digest)) &&
          (change.after !== preset.sha256 || change.after !== writeback.after)) {
        issues.push(`${label}的改动、检查与写回摘要不一致`);
      }
    }

    const { reviewedSha256, writtenSha256, verified } = manifest;
    if (!isDigest(reviewedSha256)) issues.push("验收联合摘要缺失或格式无效");
    if (!isDigest(writtenSha256)) issues.push("写回联合摘要缺失或格式无效");
    if (isDigest(reviewedSha256) && isDigest(writtenSha256) && reviewedSha256 !== writtenSha256) {
      issues.push("验收与写回的联合摘要不一致");
    }
    if (verified !== true) issues.push("写回回读未经核实");

    return { passed: issues.length === 0, issues };
  }

  window.TeamAudit = { check };
})();
