(function () {
  'use strict';

  function page(keys, requestedPage, size) {
    const total = keys.length;
    const pages = Math.max(1, Math.ceil(total / size));
    let pageNumber = 1;

    if (typeof requestedPage === 'string' && /^[1-9][0-9]*$/.test(requestedPage)) {
      const parsedPage = Number(requestedPage);
      if (Number.isSafeInteger(parsedPage)) {
        pageNumber = Math.min(parsedPage, pages);
      }
    }

    const start = (pageNumber - 1) * size;
    const end = Math.min(start + size, total);
    return { keys: keys.slice(start, end), page: pageNumber, pages, total, start, end };
  }

  window.HistorySlice = { page };
}());
