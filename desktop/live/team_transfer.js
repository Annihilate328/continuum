(() => {
  "use strict";

  const executors = new Set(["a", "b", "c", "d"]);
  const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

  function escapeText(value) {
    return String(value).replace(/[&<>"']/g, character => entities[character]);
  }

  function hasKey(object, key) {
    return object != null && Object.prototype.hasOwnProperty.call(object, key);
  }

  function latestJob(node) {
    const jobs = node?.jobs;
    const job = Array.isArray(jobs) ? jobs[jobs.length - 1] : undefined;
    return typeof job === "string" && job !== "" ? job : undefined;
  }

  function fileKey(path) {
    if (typeof path !== "string" || /[:\0]/.test(path)) return "";
    const relative = path.replaceAll("\\", "/");
    if (relative.startsWith("/") || relative.endsWith("/")) return "";
    const parts = relative.split("/");
    if (parts.includes("..")) return "";
    return parts.filter(part => part && part !== ".").join("/").toLowerCase();
  }

  function validFiles(record, upstream, nodes) {
    if (!hasKey(record, "at") || !Array.isArray(record.files)) return false;

    const latest = new Map(upstream.map(branch => [branch, latestJob(nodes[branch])]));
    const covered = new Set();
    const paths = new Set();
    for (const file of record.files) {
      const job = latest.get(file?.branch);
      if (!job || file.job !== job) return false;

      const path = fileKey(file.path);
      if (!path || paths.has(path) || typeof file.sha256 !== "string" ||
          file.sha256.length !== 64 || /[^0-9a-f]/.test(file.sha256)) return false;

      paths.add(path);
      covered.add(file.branch);
    }
    return covered.size === upstream.length;
  }

  function renderFiles(files, references) {
    const byFile = new Map(files.map(({ path }) => [path, []]));
    if (Array.isArray(references)) {
      for (const reference of references) {
        const matches = byFile.get(reference?.file);
        if (matches && Number.isSafeInteger(reference.line) && reference.line > 0 &&
            typeof reference.anchor === "string" && reference.anchor !== "") {
          matches.push(reference);
        }
      }
    }

    const cited = [...byFile.values()].filter(matches => matches.length > 0).length;
    let citationStatus = "尚未收到下游原文引用。";
    if (cited === files.length) {
      citationStatus = "下游原文引用完整。";
    } else if (cited > 0) {
      citationStatus = "已收到部分下游原文引用。";
    }

    const rows = files.map(({ branch, path, sha256 }) => {
      const excerpts = byFile.get(path).map(({ line, anchor }) =>
        `<li><small>第 ${escapeText(line)} 行</small><pre><code>${escapeText(anchor)}</code></pre></li>`
      ).join("");
      return `<li><strong>分支 ${escapeText(branch.toUpperCase())}</strong> <code>${escapeText(path)}</code>` +
        `<details><summary>SHA-256 摘要</summary><code>${escapeText(sha256)}</code></details>` +
        (excerpts ? `<ul>${excerpts}</ul>` : "") + "</li>";
    }).join("");

    return `<p><strong>只读交接文件已就绪。</strong> ${citationStatus}</p><ul>${rows}</ul>`;
  }

  function panel(content) {
    return `<section class="team-transfer">${content}</section>`;
  }

  function render(f, k) {
    if (!executors.has(k)) return "";
    const nodes = f?.nodes;
    const node = nodes?.[k];
    if (!Array.isArray(node?.depends)) return "";
    const upstream = node.depends.filter(branch => branch !== k && executors.has(branch));
    if (!upstream.length) return "";

    const reports = f.reports;
    const waiting = upstream.filter(branch => !hasKey(reports, branch));
    if (waiting.length) {
      const branches = waiting.map(branch => escapeText(branch.toUpperCase())).join("、");
      return panel(`<p>等待分支 ${branches} 交回报告。</p>`);
    }

    const job = latestJob(node);
    const handoffs = f.team?.handoffs;
    if (!job || !hasKey(handoffs, job)) {
      return panel("<p>上游报告已收齐，交接待核对。</p>");
    }

    const record = handoffs[job];
    if (!validFiles(record, upstream, nodes)) {
      return panel("<p>交接记录需核对。</p>");
    }

    const references = hasKey(reports, k) ? reports[k]?.references : undefined;
    return panel(renderFiles(record.files, references));
  }

  window.TeamTransfer = { render };
})();
