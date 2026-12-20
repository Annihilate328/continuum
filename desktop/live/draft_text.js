(function () {
  'use strict';

  const maxAge = 7 * 24 * 60 * 60 * 1000;
  const fields = ['workspace', 'project', 'text', 'at'];

  function validScope(workspace, project) {
    return typeof workspace === 'string' && workspace.length > 0 &&
      typeof project === 'string' && project.length > 0;
  }

  function validText(text) {
    return typeof text === 'string' && text.length >= 1 &&
      text.length <= 1200 && text.trim().length > 0;
  }

  function validTime(time) {
    return Number.isSafeInteger(time) && time >= 0;
  }

  function key(workspace, project) {
    if (!validScope(workspace, project)) return null;
    return 'continuum.goal.v1.' + JSON.stringify([workspace, project]);
  }

  function pack(workspace, project, text, now) {
    if (!validScope(workspace, project) || !validText(text) || !validTime(now)) {
      return null;
    }
    return JSON.stringify({ workspace, project, text, at: now });
  }

  function read(workspace, project, raw, now) {
    if (!validScope(workspace, project) || typeof raw !== 'string' || !validTime(now)) {
      return null;
    }

    let draft;
    try {
      draft = JSON.parse(raw);
    } catch {
      return null;
    }

    if (draft === null || typeof draft !== 'object' || Array.isArray(draft)) return null;
    const names = Object.keys(draft);
    if (names.length !== fields.length || !names.every((name) => fields.includes(name))) {
      return null;
    }

    const { workspace: savedWorkspace, project: savedProject, text, at } = draft;
    if (savedWorkspace !== workspace || savedProject !== project || !validText(text) ||
      !validTime(at) || at > now || now - at >= maxAge) {
      return null;
    }
    return { text, at };
  }

  window.DraftText = { pack, read, key };
})();
