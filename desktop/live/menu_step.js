(function () {
  'use strict';

  window.MenuStep = {
    index(count, current, key) {
      if (!Number.isInteger(count) || count < 1 || count > 64 ||
          !Number.isInteger(current) || current < -1 || current >= count) {
        return null;
      }

      switch (key) {
        case 'ArrowDown':
          return current === count - 1 ? 0 : current + 1;
        case 'ArrowUp':
          return current <= 0 ? count - 1 : current - 1;
        case 'Home':
          return 0;
        case 'End':
          return count - 1;
        case 'Escape':
          return -1;
        default:
          return null;
      }
    }
  };
}());
