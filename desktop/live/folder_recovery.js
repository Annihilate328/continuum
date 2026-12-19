(function () {
  "use strict";

  function describe(kind, path) {
    if (kind === "file") {
      const lastSeparator = path.lastIndexOf("\\");
      const parent = lastSeparator > path.indexOf("\\") ? path.slice(0, lastSeparator) : "";
      return { message: "当前选中的是文件，请改选文件夹。", parent, focus: true };
    }

    if (kind === "invalid") {
      return { message: "请核对输入路径，并检查是否符合目录限制。", parent: "", focus: true };
    }

    return { message: "请先核对原记录，系统不会自动重试。", parent: "", focus: false };
  }

  window.FolderRecovery = { describe };
})();
