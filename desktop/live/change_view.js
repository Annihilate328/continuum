(() => {
  "use strict";

  const marks = { add: "+", del: "-", same: "", gap: "…" };

  function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function cell(className, text, role = "cell") {
    const node = element("div", className, text);
    node.setAttribute("role", role);
    return node;
  }

  function renderRows(rows) {
    if (rows.length === 0) {
      return element("p", "change-view-empty", "没有可显示的差异行。");
    }

    const table = element("div", "change-view-table");
    table.setAttribute("role", "table");
    table.setAttribute("aria-label", "差异行");

    const heading = element("div", "change-view-row change-view-heading");
    heading.setAttribute("role", "row");
    const markHeading = cell("change-view-mark", "", "columnheader");
    markHeading.setAttribute("aria-label", "变更标记");
    heading.append(
      cell("change-view-number", "原行号", "columnheader"),
      cell("change-view-number", "新行号", "columnheader"),
      markHeading,
      cell("change-view-label", "内容", "columnheader"),
    );
    table.append(heading);

    for (const row of rows) {
      const line = element("div", "change-view-row");
      line.setAttribute("role", "row");
      line.dataset.kind = row.kind;
      const text = row.kind === "gap" ? row.text || "已省略未修改的行" : row.text;
      line.append(
        cell("change-view-number", row.old),
        cell("change-view-number", row.new),
        cell("change-view-mark", marks[row.kind]),
        cell("change-view-text", text),
      );
      table.append(line);
    }
    return table;
  }

  function renderFile(change) {
    const file = element("details", "change-view-file");
    const summary = element("summary", "change-view-summary");
    summary.append(
      element("bdi", "change-view-path", change.path),
      element("span", "change-view-total change-view-added", `新增 ${change.added} 行`),
      element("span", "change-view-total change-view-removed", `删除 ${change.removed} 行`),
    );
    file.append(summary);
    if (change.truncated) {
      file.append(element("p", "change-view-notice", "差异行已截断，文件统计仍为全量。"));
    }
    file.append(renderRows(change.rows));
    return file;
  }

  function render(changes) {
    const root = element("div", "change-view");
    if (changes.length === 0) {
      root.append(element("p", "change-view-empty", "没有文件变更。"));
    }
    for (const change of changes) {
      root.append(renderFile(change));
    }
    return root;
  }

  window.ChangeView = { render };
})();
