(function () {
  'use strict';

  function canOpen(kind, online, closed, mode) {
    if (online !== true || closed !== false) {
      return false;
    }

    switch (kind) {
      case 'permission':
        return mode === 'waiting';
      case 'receipt':
      case 'plan':
      case 'revision':
      case 'review':
      case 'close':
      case 'blocked':
        return mode === 'current';
      default:
        return false;
    }
  }

  window.InboxSafety = { canOpen };
})();
