(function () {
  'use strict';

  function describe({ count, missing, attempted, pending }) {
    if (count > missing) {
      if (missing !== 0) {
        return {
          code: 'partial',
          label: '已知小计',
          hint: '请核对缺失的回执，未计量不能按零计。',
        };
      }

      return {
        code: 'complete',
        label: '已计量',
        hint: '缓存用量另列，可单独查看。',
      };
    }

    if (pending) {
      return {
        code: 'waiting',
        label: '等待计量',
        hint: '请等待宿主通知，再核对计量回执。',
      };
    }

    if (count !== 0 || attempted) {
      return {
        code: 'missing',
        label: '未计量',
        hint: '请核对计量回执，未计量不能按零计。',
      };
    }

    return {
      code: 'none',
      label: '暂无用量记录',
      hint: '执行或登记用量后可查看记录。',
    };
  }

  window.MeterMessage = { describe };
})();
