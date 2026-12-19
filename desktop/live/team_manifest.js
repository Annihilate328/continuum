(() => {
  "use strict";

  /*
   * TeamManifest.build(f) 返回以下普通对象。未标注为布尔值的叶子值均为字符串。
   *
   * rows         [{ key, title, model, depends: [key], files: [path] }]。
   *              model 保留输入值，项目规格约定推理强度统一为 High。
   * reviews      [{ branch, verdict }]，branch 来自 review 的键。
   * authorized   [{ pool, path }]，按 pool.a 再 pool.b 拼接。
   *              pool 为原授权分组 "a" 或 "b"，执行者归属见 rows。
   * changes      [{ branch, files: [{ path, after }] }]，branch 来自 changes 的键。
   * checks       [{ path, branch, sha256, check }]
   * written      [{ path, after }]，来自 integration.files。
   * reviewedSha256  验收联合摘要。
   * writtenSha256   写回联合摘要。
   * verified        写回回读核实布尔值。
   *
   * 除 authorized 要求两个授权组均为数组外，缺失或为 null 的字段输出 null。
   * 为 null 的对象项保留记录位置，对应的字段为 null。空映射转为空数组。
   * 空数组、空字符串和 false 原样保留，数组保留原顺序和条数。
   * 字段类型不符或路径含绝对前缀时抛出 TypeError。摘要和分工关系由下游核对。
   */

  function record(value, field) {
    if (value == null) return null;
    if (typeof value !== "object" || Array.isArray(value)) {
      throw new TypeError(`${field} 应为对象`);
    }
    return value;
  }

  function list(value, field, project) {
    if (value == null) return null;
    if (!Array.isArray(value)) throw new TypeError(`${field} 应为数组`);
    return Array.from(value, project);
  }

  function entries(value, field, project) {
    const source = record(value, field);
    if (source === null) return null;
    return Object.entries(source).map(project);
  }

  function scalar(value, type, field) {
    if (value == null) return null;
    if (typeof value !== type) throw new TypeError(`${field} 的类型应为 ${type}`);
    return value;
  }

  function path(value, field) {
    const result = scalar(value, "string", field);
    if (result !== null && /^(?:[\\/]|[a-z][a-z0-9+.-]*:)/i.test(result.trimStart())) {
      throw new TypeError(`${field} 应为相对路径`);
    }
    return result;
  }

  function fileVersion(value, field) {
    const file = record(value, field);
    return {
      path: path(file?.path, `${field}.path`),
      after: scalar(file?.after, "string", `${field}.after`),
    };
  }

  function build(f) {
    const source = record(f, "协作对象");
    if (source === null) throw new TypeError("缺少协作对象");

    const team = record(source.team, "team");
    const development = record(source.development, "development");
    const pool = record(development?.pool, "development.pool");
    const integration = record(development?.integration, "development.integration");
    const autonomy = record(source.autonomy, "autonomy");

    const authorized = ["a", "b"].flatMap((group) => {
      const field = `development.pool.${group}`;
      const files = list(pool?.[group], field, (value) => ({
        pool: group,
        path: path(value, field),
      }));
      if (files === null) throw new TypeError(`缺少 ${field}`);
      return files;
    });

    return {
      rows: list(team?.rows, "team.rows", (value) => {
        const row = record(value, "team.rows 项");
        return {
          key: scalar(row?.key, "string", "team.rows.key"),
          title: scalar(row?.title, "string", "team.rows.title"),
          model: scalar(row?.model, "string", "team.rows.model"),
          depends: list(row?.depends, "team.rows.depends", (key) =>
            scalar(key, "string", "team.rows.depends 项")),
          files: list(row?.files, "team.rows.files", (value) =>
            path(value, "team.rows.files 项")),
        };
      }),
      reviews: entries(source.review, "review", ([branch, value]) => {
        const review = record(value, "review 项");
        return { branch, verdict: scalar(review?.verdict, "string", "review.verdict") };
      }),
      authorized,
      changes: entries(development?.changes, "development.changes", ([branch, value]) => ({
        branch,
        files: list(value, "development.changes 项", (file) =>
          fileVersion(file, "development.changes 文件")),
      })),
      checks: list(autonomy?.checks, "autonomy.checks", (value) => {
        const check = record(value, "autonomy.checks 项");
        return {
          path: path(check?.path, "autonomy.checks.path"),
          branch: scalar(check?.branch, "string", "autonomy.checks.branch"),
          sha256: scalar(check?.sha256, "string", "autonomy.checks.sha256"),
          check: scalar(check?.check, "string", "autonomy.checks.check"),
        };
      }),
      written: list(integration?.files, "development.integration.files", (file) =>
        fileVersion(file, "development.integration.files 项")),
      reviewedSha256: scalar(development?.reviewed_sha256, "string", "development.reviewed_sha256"),
      writtenSha256: scalar(integration?.sha256, "string", "development.integration.sha256"),
      verified: scalar(integration?.verified, "boolean", "development.integration.verified"),
    };
  }

  window.TeamManifest = { build };
})();
