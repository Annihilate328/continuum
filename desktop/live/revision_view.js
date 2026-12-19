(() => {
  "use strict";

  const fileActions = new Map([
    ["add", "新增"],
    ["modify", "修改"],
  ]);
  const reviewVerdicts = new Map([
    ["pass", "验收通过"],
    ["revise", "要求返工"],
    ["blocked", "验收受阻"],
  ]);
  const tokenFormat = new Intl.NumberFormat("zh-CN");

  function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function compareButton(label, version, onClick) {
    const button = element("button", "revision-view-open", label);
    button.type = "button";
    button.append(element("span", "revision-view-context", `（${version}）`));
    button.addEventListener("click", onClick);
    return button;
  }

  function renderReview(review) {
    const section = element("div", "revision-view-review");
    if (review == null) {
      section.append(element("p", "revision-view-review-status", "未核验"));
      return section;
    }

    const verdict = reviewVerdicts.get(review.verdict) ?? "验收结论未知";
    const details = element("details", "revision-view-review-details");
    details.append(
      element("summary", "revision-view-review-summary", `${verdict} · 查看理由`),
      element("p", "revision-view-review-reason", review.reason || "未提供验收理由。"),
    );
    const request = element("p", "revision-view-review-request", "验收请求 ID ");
    request.append(element("bdi", "revision-view-review-id", review.id ?? "未知"));
    section.append(details, request);
    return section;
  }

  function formatTokens(value) {
    return value == null ? "未知" : tokenFormat.format(value);
  }

  function renderEntry(entry, onOpen) {
    const { id, branch, attempt, current, used, cached, files, previous, review } = entry;
    const version = `分支 ${branch.toUpperCase()} 第 ${attempt} 轮`;
    const item = element("li", "revision-view-entry");
    const heading = element("div", "revision-view-heading");
    const state = element("span", "revision-view-state", current ? "当前版本" : "历史版本");
    if (current) state.classList.add("revision-view-current");

    const actions = element("div", "revision-view-actions");
    actions.append(compareButton("对比起始版", version, () => onOpen(id, "original")));
    if (previous != null) {
      actions.append(compareButton("对比上一版", version, () => onOpen(id, "previous")));
    }
    heading.append(element("strong", "revision-view-version", version), state, actions);

    const usage = element("div", "revision-view-usage");
    usage.append(
      element("span", "revision-view-count", `Token 用量 ${formatTokens(used)}`),
      element("span", "revision-view-count", `缓存 Token ${formatTokens(cached)}`),
    );

    const fileList = element("ul", "revision-view-files");
    fileList.setAttribute("role", "list");
    for (const file of files) {
      const row = element("li", "revision-view-file");
      row.append(
        element("span", "revision-view-action", fileActions.get(file.action) ?? "未知操作"),
        element("bdi", "revision-view-path", file.path),
      );
      fileList.append(row);
    }

    item.append(heading, renderReview(review), usage, fileList);
    return item;
  }

  function render(entries, onOpen) {
    const root = element("div", "revision-view");
    if (entries.length === 0) {
      root.append(element("p", "revision-view-empty", "暂无交付版本。"));
      return root;
    }

    const list = element("ul", "revision-view-list");
    list.setAttribute("role", "list");
    for (const entry of entries) {
      list.append(renderEntry(entry, onOpen));
    }
    root.append(list);
    return root;
  }

  window.RevisionView = { render };
})();
