(function () {
  'use strict';

  function unique(keys) {
    if (!Array.isArray(keys)) {
      return [];
    }

    const length = keys.length;
    const indices = [];
    for (const property of Object.getOwnPropertyNames(keys)) {
      const index = Number(property);
      if (Number.isInteger(index) && index >= 0 && index < length && String(index) === property) {
        indices.push(index);
      }
    }
    indices.sort((left, right) => left - right);

    const seen = new Set();
    const firstIndices = [];
    for (const index of indices) {
      if (!Object.prototype.hasOwnProperty.call(keys, index)) {
        continue;
      }

      const key = keys[index];
      if (typeof key !== 'string' || key.length === 0 || key.trim() !== key || seen.has(key)) {
        continue;
      }

      seen.add(key);
      firstIndices.push(index);
    }
    return firstIndices;
  }

  window.InboxKeys = { unique };
}());
